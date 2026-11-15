# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
import onnxruntime as ort
import rasterio
from rasterio.enums import Resampling
from rasterio.windows import Window
from shapely import STRtree
from shapely.geometry import Polygon, mapping

from .core import UserError, inside
from .runtime import initialize_cuda


def run(root: Path, params: dict, progress: Callable) -> dict:
    model = Path(params["model_path"])
    with model.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest.lower() != params["model_sha256"].lower():
        raise UserError("模型校验值不匹配", "model_hash_mismatch")
    if params["device"] == "cuda:0":
        initialize_cuda()
    providers = ort.get_available_providers()
    use_cuda = params["device"] == "cuda:0" and "CUDAExecutionProvider" in providers
    selected = (
        ["CUDAExecutionProvider", "CPUExecutionProvider"] if use_cuda else ["CPUExecutionProvider"]
    )
    progress(
        0.01, "加载模型" if use_cuda or params["device"] == "cpu" else "CUDA 不可用，已回退 CPU"
    )
    options = ort.SessionOptions()
    profile = os.environ.get("YZPT_ORT_PROFILE")
    if profile:
        Path(profile).mkdir(parents=True, exist_ok=True)
        options.enable_profiling = True
        options.profile_file_prefix = str(Path(profile) / "inference")
    try:
        session = ort.InferenceSession(str(model), sess_options=options, providers=selected)
    except Exception:
        if not use_cuda:
            raise
        session = ort.InferenceSession(
            str(model), sess_options=options, providers=["CPUExecutionProvider"]
        )
        use_cuda = False
        progress(0.02, "CUDA 初始化失败，已回退 CPU")
    if use_cuda and "CUDAExecutionProvider" not in session.get_providers():
        use_cuda = False
        progress(0.02, "CUDA 运行库不可用，已回退 CPU")
    model_input = session.get_inputs()[0]
    input_shape = model_input.shape
    if len(input_shape) != 4 or input_shape[1] != 3:
        raise UserError("模型输入须为 NCHW 三波段影像", "unsupported_model")
    ih = int(input_shape[2]) if isinstance(input_shape[2], int) else 960
    iw = int(input_shape[3]) if isinstance(input_shape[3], int) else 960
    candidates: list[tuple[Polygon, float]] = []
    with rasterio.open(inside(root, params["path_rel"])) as src:
        if src.count < 3:
            raise UserError("自动标注需要至少三个波段", "rgb_required")
        tile = params["tile_size"]
        stride = max(1, int(tile * 0.8))

        def offsets(length: int) -> list[int]:
            positions = list(range(0, max(1, length - tile + 1), stride))
            if length > tile and positions[-1] != length - tile:
                positions.append(length - tile)
            return positions

        overview = params.get("mode", "tiled") == "overview"
        windows = (
            [(0, 0)]
            if overview
            else [(x, y) for y in offsets(src.height) for x in offsets(src.width)]
        )
        for step, (x, y) in enumerate(windows):
            width, height = (
                (src.width, src.height)
                if overview
                else (min(tile, src.width - x), min(tile, src.height - y))
            )
            sample_ratio = min(1, iw / width, ih / height)
            sw, sh = max(1, round(width * sample_ratio)), max(1, round(height * sample_ratio))
            image = src.read(
                [1, 2, 3],
                window=Window(x, y, width, height),
                out_shape=(3, sh, sw),
                resampling=Resampling.bilinear,
                masked=True,
            )
            if np.ma.getmaskarray(image).all():
                continue
            rgb = image.filled(0).transpose(1, 2, 0)
            if rgb.dtype != np.uint8:
                rgb = rgb.astype(np.float32)
                low, high = np.percentile(rgb[np.isfinite(rgb)], [2, 98])
                rgb = np.clip((rgb - low) / max(high - low, 1e-8) * 255, 0, 255).astype(np.uint8)
            ratio = min(iw / sw, ih / sh)
            rw, rh = round(sw * ratio), round(sh * ratio)
            dx, dy = (iw - rw) // 2, (ih - rh) // 2
            padded = np.full((ih, iw, 3), 114, dtype=np.uint8)
            padded[dy : dy + rh, dx : dx + rw] = cv2.resize(rgb, (rw, rh))
            blob = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], dtype=np.float32) / 255
            outputs = session.run(None, {model_input.name: blob})
            if len(outputs) != 2:
                raise UserError("模型须为 YOLO 分割 ONNX（检测头与掩膜头）", "unsupported_model")
            detection, proto = outputs
            if detection.ndim != 3 or proto.ndim != 4:
                raise UserError("模型输出形状不受支持", "unsupported_model")
            values = detection[0].T
            masks = proto[0]
            nm, mh, mw = masks.shape
            nc = values.shape[1] - 4 - nm
            if nc < 1:
                raise UserError("模型类别数无效", "unsupported_model")
            scores = values[:, 4 : 4 + nc].max(axis=1)
            keep = scores >= params["confidence"]
            values, scores = values[keep], scores[keep]
            boxes = values[:, :4].copy()
            boxes[:, 0:2] -= boxes[:, 2:4] / 2
            indices = cv2.dnn.NMSBoxes(
                boxes.tolist(), scores.tolist(), params["confidence"], params["iou"]
            )
            for index in np.asarray(indices).flatten():
                box = boxes[index]
                logits = values[index, -nm:] @ masks.reshape(nm, -1)
                mask = (1 / (1 + np.exp(-np.clip(logits, -60, 60)))).reshape(mh, mw)
                # Crop at prototype resolution before interpolation (YOLO segmentation contract).
                columns, rows = np.arange(mw)[None, :], np.arange(mh)[:, None]
                mask *= (
                    (columns >= box[0] * mw / iw)
                    & (columns < (box[0] + box[2]) * mw / iw)
                    & (rows >= box[1] * mh / ih)
                    & (rows < (box[1] + box[3]) * mh / ih)
                )
                mask = cv2.resize(mask, (iw, ih))
                mask[:dy, :] = 0
                mask[dy + rh :, :] = 0
                mask[:, :dx] = 0
                mask[:, dx + rw :] = 0
                contours, _ = cv2.findContours(
                    (mask > 0.5).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                for contour in contours:
                    if cv2.contourArea(contour) < 16:
                        continue
                    contour = cv2.approxPolyDP(contour, 0.01 * cv2.arcLength(contour, True), True)
                    points = [
                        src.transform
                        * (
                            float(np.clip((px - dx) / rw, 0, 1) * width + x),
                            float(np.clip((py - dy) / rh, 0, 1) * height + y),
                        )
                        for px, py in contour[:, 0]
                    ]
                    if len(points) >= 3:
                        polygon = Polygon(points)
                        if polygon.is_valid and not polygon.is_empty:
                            candidates.append((polygon, float(scores[index])))
            progress(0.05 + 0.90 * (step + 1) / len(windows), f"分块 {step + 1}/{len(windows)}")
        crs = src.crs.to_string()
    # Remove duplicate predictions in overlapping tile margins using polygon IoU.
    candidates.sort(key=lambda item: item[1], reverse=True)
    geometries = [item[0] for item in candidates]
    tree = STRtree(geometries)
    removed: set[int] = set()
    features = []
    for index, (polygon, score) in enumerate(candidates):
        if index in removed:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": mapping(polygon),
                "properties": {"source": "auto", "confidence": score},
            }
        )
        for other in tree.query(polygon, predicate="intersects"):
            if other > index:
                overlap = polygon.intersection(geometries[other]).area
                if overlap / max(polygon.union(geometries[other]).area, 1e-30) > params["iou"]:
                    removed.add(int(other))
    if not features:
        raise UserError("未识别到有效小区", "no_detections")
    execution = {}
    if profile:
        events = json.loads(Path(session.end_profiling()).read_text("utf-8"))
        for event in events:
            provider = event.get("args", {}).get("provider")
            if provider:
                execution[provider] = execution.get(provider, 0) + 1
    progress(1, "标注待确认")
    return {
        "pending": {"type": "FeatureCollection", "features": features, "crs": crs, "revision": 0},
        "device": "cuda:0" if use_cuda else "cpu",
        "model": {
            "sha256": digest,
            "source": params["model_source"],
            "license": params["model_license"],
            "execution": execution,
        },
    }
