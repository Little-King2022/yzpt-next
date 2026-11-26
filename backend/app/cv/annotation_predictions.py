"""Candidate inference for annotation checks. These findings are not evaluation metrics."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

from ..core import UserError, inside
from ..legacy_models.inference import (
    classification_tensor,
    decode,
    nms,
    semantic_classes,
    semantic_tensor,
)
from ..phenotyping.detection import letterbox
from . import dataset


def _regions(values: np.ndarray, classes: list[int], *, background: int = 0) -> list[dict]:
    regions = []
    for index, label in enumerate(classes):
        binary = (values == index + background).astype(np.uint8)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            if w * h < 9:
                continue
            polygon = (
                contour.reshape(-1, 2).tolist()
                if len(contour) >= 3 and cv2.contourArea(contour)
                else None
            )
            regions.append(
                {"bbox": [x, y, w, h], "polygon": polygon, "class_id": label, "score": None}
            )
    return regions


def _instance(
    outputs: list[np.ndarray],
    classes: list[int],
    image_shape: tuple[int, int],
    ratio: float,
    dx: int,
    dy: int,
    size: int,
    confidence: float,
) -> list[dict]:
    """Decode YOLO segmentation exports with either anchor channels or end-to-end rows."""
    rows = np.squeeze(outputs[0], axis=0)
    proto = np.squeeze(outputs[1], axis=0)
    mask_channels = proto.shape[0]
    height, width = image_shape
    if rows.shape[-1] == 6 + mask_channels:
        xyxy, scores, labels, coeffs = rows[:, :4], rows[:, 4], rows[:, 5], rows[:, 6:]
    else:
        channels = 4 + len(classes) + mask_channels
        if rows.shape[0] == channels:
            rows = rows.T
        if rows.shape[-1] != channels:
            raise UserError("候选分割模型输出不受支持", "cv_candidate_output", 422)
        center, extent = rows[:, :2], rows[:, 2:4] / 2
        xyxy = np.concatenate((center - extent, center + extent), axis=1)
        logits = rows[:, 4 : 4 + len(classes)]
        labels, scores, coeffs = (
            logits.argmax(axis=1),
            logits.max(axis=1),
            rows[:, 4 + len(classes) :],
        )
    predictions = []
    for index in np.flatnonzero(scores >= confidence):
        label = int(labels[index])
        if not 0 <= label < len(classes):
            continue
        x1, y1, x2, y2 = xyxy[index]
        left, right = np.clip((np.array([x1, x2]) - dx) / ratio, 0, width)
        top, bottom = np.clip((np.array([y1, y2]) - dy) / ratio, 0, height)
        if left >= right or top >= bottom:
            continue
        bounds = [float(left), float(top), float(right - left), float(bottom - top)]
        predictions.append(
            {
                "bbox": bounds,
                "box": bounds,
                "class_id": classes[label],
                "score": float(scores[index]),
                "confidence": float(scores[index]),
                "index": index,
            }
        )
    # Suppression is class-aware. The application detection decoder uses the same area convention.
    kept = []
    for label in classes:
        kept.extend(nms([row for row in predictions if row["class_id"] == label], confidence, 0.5))
    return [
        _mask_polygon(row, proto, coeffs[row["index"]], image_shape, ratio, dx, dy, size)
        for row in kept
    ]


def _mask_polygon(
    row: dict,
    proto: np.ndarray,
    coefficients: np.ndarray,
    image_shape: tuple[int, int],
    ratio: float,
    dx: int,
    dy: int,
    size: int,
) -> dict:
    logits = (coefficients @ proto.reshape(proto.shape[0], -1)).reshape(proto.shape[1:])
    grid = cv2.resize(logits, (size, size), interpolation=cv2.INTER_LINEAR)
    height, width = image_shape
    left, top, w, h = row["bbox"]
    scaled_x, scaled_y = int(left * ratio + dx), int(top * ratio + dy)
    crop = grid[
        scaled_y : min(size, int(np.ceil((top + h) * ratio + dy))),
        scaled_x : min(size, int(np.ceil((left + w) * ratio + dx))),
    ]
    if crop.size:
        contours, _ = cv2.findContours(
            (crop > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if contours:
            contour = max(contours, key=cv2.contourArea)
            if len(contour) >= 3 and cv2.contourArea(contour) > 0:
                points = (contour.reshape(-1, 2) + [scaled_x - dx, scaled_y - dy]) / ratio
                row["polygon"] = np.clip(points, [0, 0], [width, height]).tolist()
    return row


def predictor(
    root: Path, candidate: dict, classes: list[str], confidence: float
) -> Callable[[dict], list[dict]]:
    import onnxruntime as ort

    from .jobs import cv2_rgb

    path = inside(root, root / candidate["onnx_rel"])
    if dataset.file_digest(path) != candidate["onnx_sha256"]:
        raise UserError("候选模型文件校验失败", "cv_candidate_hash_mismatch", 409)
    config = ort.SessionOptions()
    config.intra_op_num_threads = 2
    session = ort.InferenceSession(
        str(path), sess_options=config, providers=["CPUExecutionProvider"]
    )
    input_name = session.get_inputs()[0].name
    size = candidate["input_size"][0]
    task = candidate["task_type"]
    labels = [classes.index(name) for name in candidate["classes"]]

    def predict(image: dict) -> list[dict]:
        rgb = cv2_rgb(inside(root, root / image["blob"]))
        height, width = rgb.shape[:2]
        if task == "image_classification":
            inputs = classification_tensor(
                rgb, {"type": "resize_shorter_center_crop", "size": size}
            )
            scores = session.run(None, {input_name: inputs})[0].reshape(-1)
            index = int(scores.argmax())
            return (
                [{"class_id": labels[index], "score": float(scores[index])}]
                if scores[index] >= confidence
                else []
            )
        if task == "semantic_segmentation":
            inputs = semantic_tensor(rgb, candidate["preprocessing"])
            logits = session.run(None, {input_name: inputs})[0][0]
            return _regions(semantic_classes(logits, width, height), labels, background=1)
        inputs, ratio, dx, dy = letterbox(rgb, size)
        outputs = session.run(None, {input_name: inputs})
        if task == "instance_segmentation":
            return _instance(outputs, labels, (height, width), ratio, dx, dy, size, confidence)
        predictions = decode(
            outputs[0],
            candidate["classes"],
            ratio,
            dx,
            dy,
            width,
            height,
            confidence,
            candidate.get("output_format"),
        )
        return [
            {
                "class_id": classes.index(row["class_name"]),
                "bbox": row["box"],
                "score": row["confidence"],
            }
            for row in nms(predictions, confidence, 0.5)
        ]

    return predict
