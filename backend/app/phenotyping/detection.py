from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from rasterio.errors import WindowError
from rasterio.features import geometry_mask, geometry_window
from rasterio.warp import transform_geom
from rasterio.windows import Window
from shapely.geometry import Point, Polygon, mapping, shape

from ..core import UserError
from ..model_library import resolve
from .kernel import windows


def letterbox(rgb: np.ndarray, size: int = 640) -> tuple[np.ndarray, float, int, int]:
    height, width = rgb.shape[:2]
    ratio = min(size / width, size / height)
    resized_width, resized_height = max(1, round(width * ratio)), max(1, round(height * ratio))
    dx, dy = (size - resized_width) // 2, (size - resized_height) // 2
    padded = np.full((size, size, 3), 114, dtype=np.uint8)
    padded[dy:dy + resized_height, dx:dx + resized_width] = cv2.resize(
        rgb, (resized_width, resized_height), interpolation=cv2.INTER_LINEAR)
    blob = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], dtype=np.float32) / 255
    return blob, ratio, dx, dy


def decode(output: np.ndarray, ratio: float, dx: int, dy: int, width: int, height: int,
           confidence: float, iou: float) -> list[tuple[list[float], float]]:
    """The bundled model exports [batch, xywh + one class score, anchors], without objectness."""
    if output.ndim != 3 or output.shape[0] != 1 or output.shape[1] != 5:
        raise UserError("穗数模型输出形状不受支持", "unsupported_detection_model")
    values = output[0].T
    values = values[np.isfinite(values).all(axis=1) & (values[:, 4] >= confidence)
                    & (values[:, 4] <= 1) & (values[:, 2] > 0) & (values[:, 3] > 0)]
    if not len(values):
        return []
    boxes = values[:, :4].copy().astype("float64")
    boxes[:, :2] -= boxes[:, 2:] / 2
    boxes[:, 0] = (boxes[:, 0] - dx) / ratio
    boxes[:, 1] = (boxes[:, 1] - dy) / ratio
    boxes[:, 2:] /= ratio
    original_centers = boxes[:, :2] + boxes[:, 2:] / 2
    right = np.clip(boxes[:, 0] + boxes[:, 2], 0, width)
    bottom = np.clip(boxes[:, 1] + boxes[:, 3], 0, height)
    boxes[:, 0] = np.clip(boxes[:, 0], 0, width)
    boxes[:, 1] = np.clip(boxes[:, 1], 0, height)
    boxes[:, 2], boxes[:, 3] = right - boxes[:, 0], bottom - boxes[:, 1]
    keep = ((boxes[:, 2] > 0) & (boxes[:, 3] > 0)
            & (original_centers[:, 0] >= 0) & (original_centers[:, 0] < width)
            & (original_centers[:, 1] >= 0) & (original_centers[:, 1] < height))
    boxes, scores = boxes[keep], values[keep, 4]
    indices = cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), confidence, iou)
    return [(boxes[int(index)].tolist(), float(scores[int(index)]))
            for index in np.asarray(indices).flatten()]


def tiled_windows(extent: Window, size: int = 640, stride: int = 512) -> list[Window]:
    def offsets(length: int) -> list[int]:
        values = list(range(0, max(1, length - size + 1), stride))
        if length > size and values[-1] != length - size:
            values.append(length - size)
        return values

    return [Window(extent.col_off + x, extent.row_off + y,
                   min(size, extent.width - x), min(size, extent.height - y))
            for y in offsets(int(extent.height)) for x in offsets(int(extent.width))]


class PanicleDetector:
    def __init__(self, params: dict):
        import onnxruntime as ort

        self.params = params
        model = resolve(params["detection_model_id"])
        if model.task != "panicle_detection":
            raise UserError("须选择穗数检测模型", "model_task_mismatch")
        with Path(model.path).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != model.sha256 or (params.get("_model") and
                                     params["_model"]["sha256"] != digest):
            raise UserError("穗数模型校验值不匹配", "model_hash_mismatch")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(model.path, sess_options=options,
                                            providers=["CPUExecutionProvider"])
        inputs, outputs = self.session.get_inputs(), self.session.get_outputs()
        if len(inputs) != 1 or inputs[0].shape != [1, 3, 640, 640] or len(outputs) != 1:
            raise UserError("穗数模型须接受 640×640 RGB 并输出单类检测框", "unsupported_detection_model")
        self.input_name = inputs[0].name
        self.model = {"id": model.id, "version": model.version, "sha256": digest,
                      "source": model.source, "input_size": [640, 640], "classes": model.classes,
                      "provider": "CPUExecutionProvider", "onnxruntime": ort.__version__}

    def plot(self, source, feature: dict, crs: str, progress: Callable) -> tuple[dict, list[dict]]:
        geometry = transform_geom(crs, source.crs, feature["geometry"])
        polygon = shape(geometry)
        flags = ["agricultural_accuracy_unverified"]
        raster_footprint = Polygon([source.transform * corner for corner in [
            (0, 0), (source.width, 0), (source.width, source.height), (0, source.height)]])
        if not raster_footprint.buffer(min(source.res) * 1e-7).covers(polygon):
            flags.append("partial_raster_coverage")
        try:
            extent = geometry_window(source, [geometry])
        except WindowError:
            return self.summary(None, 0, flags + ["outside_raster"], source, []), []
        indexes = [self.params["band_map"][role] for role in ("red", "green", "blue")]
        valid_pixel_count = 0
        footprint_count = 0
        for window in windows(extent):
            raw = source.read(indexes, window=window, masked=True)
            within = geometry_mask([geometry], (int(window.height), int(window.width)),
                                   source.window_transform(window), invert=True, all_touched=False)
            valid = ~np.ma.getmaskarray(raw).any(axis=0) & np.isfinite(raw.data).all(axis=0)
            valid_pixel_count += int((valid & within).sum())
            footprint_count += int(within.sum())
        if not valid_pixel_count:
            return self.summary(None, 0, flags + ["no_valid_pixels"], source, []), []
        if valid_pixel_count < self.params["min_valid_pixels"]:
            flags.append("low_pixel_count")
        if valid_pixel_count < footprint_count * 0.5:
            flags.append("high_invalid_fraction")
        if any(source.dtypes[index - 1] != "uint8" for index in indexes):
            flags.append("radiometric_scaling_unverified")
        predictions = []
        scaling = []
        blocks = tiled_windows(extent)
        for step, window in enumerate(blocks):
            raw = source.read(indexes, window=window, masked=True)
            valid = ~np.ma.getmaskarray(raw).any(axis=0) & np.isfinite(raw.data).all(axis=0)
            if not valid.any():
                continue
            image = raw.filled(0).transpose(1, 2, 0)
            if image.dtype == np.uint8:
                low, high = 0.0, 255.0
            else:
                low, high = [float(value) for value in np.percentile(image[valid], [2, 98])]
                image = np.clip((image.astype("float64") - low) / max(high - low, 1e-12)
                                * 255, 0, 255).astype("uint8")
            image[~valid] = 0
            scaling.append({"window": [int(window.col_off), int(window.row_off),
                                        int(window.width), int(window.height)],
                            "low": low, "high": high,
                            "method": "identity_uint8" if raw.dtype == np.uint8 else "tile_p2_p98"})
            blob, ratio, dx, dy = letterbox(image)
            outputs = self.session.run(None, {self.input_name: blob})
            decoded = decode(outputs[0], ratio, dx, dy, int(window.width), int(window.height),
                             self.params["detection_confidence"], self.params["detection_iou"])
            for box, score in decoded:
                x, y, width, height = box
                center_col, center_row = x + width / 2, y + height / 2
                pixel_col, pixel_row = min(int(window.width) - 1, int(center_col)), min(
                    int(window.height) - 1, int(center_row))
                if not valid[pixel_row, pixel_col]:
                    continue
                center = source.transform * (center_col + window.col_off,
                                             center_row + window.row_off)
                if not polygon.contains(Point(center)):
                    continue
                predictions.append(([x + window.col_off, y + window.row_off, width, height], score))
            progress((step + 1) / len(blocks), "穗数模型检测")
        # One NMS across all overlapping blocks of this plot prevents repeated counting.
        indices = cv2.dnn.NMSBoxes([box for box, _ in predictions],
                                  [score for _, score in predictions],
                                  self.params["detection_confidence"], self.params["detection_iou"])
        features = []
        for index in np.asarray(indices).flatten():
            (x, y, width, height), score = predictions[int(index)]
            box = Polygon([source.transform * point for point in [
                (x, y), (x + width, y), (x + width, y + height), (x, y + height)]])
            features.append({"type": "Feature", "geometry": mapping(box), "properties": {
                "plot_id": str(feature["id"]), "plot_code": feature["properties"]["plot_code"],
                "confidence": score, "class": "spike", "model_id": self.model["id"]}})
        return self.summary(len(features), valid_pixel_count, flags, source, scaling), features

    def summary(self, count: int | None, valid_pixels: int, flags: list[str], source,
                scaling: list[dict]) -> dict:
        return {"mean": count, "min": count, "max": count,
                "std": 0.0 if count is not None else None, "count": count or 0,
                "valid_pixel_count": valid_pixels, "vegetation_pixel_count": None,
                "qc": flags, "model": self.model,
                "input_resolution": list(source.res), "input_crs": source.crs.to_string(),
                "radiometric_scaling": scaling, "density": None,
                "detection_definition": "boxes with center strictly inside saved polygon; valid center pixel; cross-tile IoU NMS; no density conversion"}
