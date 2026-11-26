from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from shapely.geometry import Point, Polygon, mapping

from ..core import UserError
from ..model_library import resolve
from ..phenotyping.detection import letterbox, tiled_windows
from ..runtime import initialize_cuda


def nms(candidates: list[dict], confidence: float, iou: float) -> list[dict]:
    selected = []
    for class_id in sorted({item["class_id"] for item in candidates}):
        rows = [item for item in candidates if item["class_id"] == class_id]
        indices = cv2.dnn.NMSBoxes([item["box"] for item in rows],
                                  [item["confidence"] for item in rows], confidence, iou)
        selected.extend(rows[int(index)] for index in np.asarray(indices).flatten())
    return selected


END_TO_END = "end2end_xyxy_score_class"


def decode_end2end(output: np.ndarray, classes: list[str], ratio: float, dx: int, dy: int,
                   width: int, height: int, confidence: float) -> list[dict]:
    """NMS-free exports (YOLO26): [1, max_det, 6] rows of x1, y1, x2, y2, score, class."""
    if output.ndim != 3 or output.shape[0] != 1 or output.shape[2] != 6:
        raise UserError("检测模型输出形状无效", "unsupported_detection_model")
    result = []
    for x1, y1, x2, y2, score, class_value in output[0]:
        if not np.isfinite([x1, y1, x2, y2, score, class_value]).all():
            continue
        class_id = int(round(float(class_value)))
        if score < confidence or score > 1 or not 0 <= class_id < len(classes):
            continue
        left, top = (float(x1) - dx) / ratio, (float(y1) - dy) / ratio
        right, bottom = (float(x2) - dx) / ratio, (float(y2) - dy) / ratio
        center_x, center_y = (left + right) / 2, (top + bottom) / 2
        if not (0 <= center_x < width and 0 <= center_y < height):
            continue
        left, top = max(0.0, left), max(0.0, top)
        right, bottom = min(float(width), right), min(float(height), bottom)
        if right > left and bottom > top:
            result.append({"box": [left, top, right - left, bottom - top], "class_id": class_id,
                           "class_name": classes[class_id], "confidence": float(score)})
    return result


def decode(output: np.ndarray, classes: list[str], ratio: float, dx: int, dy: int,
           width: int, height: int, confidence: float, layout: str | None = None) -> list[dict]:
    if layout == END_TO_END:
        return decode_end2end(output, classes, ratio, dx, dy, width, height, confidence)
    if output.ndim != 3 or output.shape[0] != 1:
        raise UserError("检测模型输出形状无效", "unsupported_detection_model")
    count = len(classes)
    values = output[0]
    if values.shape[0] in {4 + count, 5 + count}:
        values = values.T
    if values.shape[1] not in {4 + count, 5 + count}:
        raise UserError("检测模型类别与输出不一致", "unsupported_detection_model")
    values = values[np.isfinite(values).all(axis=1)]
    objectness = values[:, 4] if values.shape[1] == count + 5 else np.ones(len(values))
    scores = values[:, -count:]
    class_ids = scores.argmax(axis=1)
    confidences = scores[np.arange(len(scores)), class_ids] * objectness
    result = []
    for value, class_id, score in zip(values, class_ids, confidences, strict=True):
        if score < confidence or score > 1 or value[2] <= 0 or value[3] <= 0:
            continue
        center_x, center_y = (float(value[0]) - dx) / ratio, (float(value[1]) - dy) / ratio
        if not (0 <= center_x < width and 0 <= center_y < height):
            continue
        box_width, box_height = float(value[2]) / ratio, float(value[3]) / ratio
        left, top = max(0, center_x - box_width / 2), max(0, center_y - box_height / 2)
        right, bottom = min(width, center_x + box_width / 2), min(height, center_y + box_height / 2)
        if right > left and bottom > top:
            result.append({"box": [left, top, right - left, bottom - top],
                           "class_id": int(class_id), "class_name": classes[int(class_id)],
                           "confidence": float(score)})
    return result


def to_rgb(raw: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, dict]:
    image = np.asarray(raw).transpose(1, 2, 0)
    if image.dtype == np.uint8:
        output = image.copy()
        scaling = {"method": "identity_uint8", "low": 0, "high": 255}
    else:
        low, high = [float(value) for value in np.percentile(image[valid], [2, 98])]
        output = np.clip((np.nan_to_num(image.astype("float64"), nan=low) - low)
                         / max(high - low, 1e-12) * 255, 0, 255).astype("uint8")
        scaling = {"method": "window_p2_p98", "low": low, "high": high}
    output[~valid] = 114
    return output, scaling


def classification_tensor(image: np.ndarray, preprocessing: dict) -> np.ndarray:
    if preprocessing.get("type") == "dinov3_square":
        from ..cv.dinov3_io import pixel_tensor

        return pixel_tensor(image, preprocessing)[None]
    size = int(preprocessing.get("size", 224))
    picture = Image.fromarray(image, "RGB")
    if preprocessing.get("type") == "resize_shorter_center_crop":
        width, height = picture.size
        target = (size, int(size * height / width)) if width <= height else (
            int(size * width / height), size)
        picture = picture.resize(target, Image.Resampling.BILINEAR)
        left, top = round((picture.width - size) / 2), round((picture.height - size) / 2)
        picture = picture.crop((left, top, left + size, top + size))
    else:
        picture = picture.resize((size, size), Image.Resampling.BILINEAR)
    values = np.asarray(picture, dtype="float32") / 255
    mean = np.asarray(preprocessing.get("mean", [0, 0, 0]), dtype="float32")
    std = np.asarray(preprocessing.get("std", [1, 1, 1]), dtype="float32")
    return np.ascontiguousarray(((values - mean) / std).transpose(2, 0, 1)[None])


def semantic_tensor(image: np.ndarray, preprocessing: dict) -> np.ndarray:
    """RGB uint8 -> (1, 3, S, S); identical to the cv-train runner's canonical semantic input."""
    if preprocessing.get("type") == "dinov3_square":
        from ..cv.dinov3_io import pixel_tensor

        return pixel_tensor(image, preprocessing)[None]
    size = int(preprocessing["size"])
    resized = cv2.resize(image, (size, size), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
    mean = np.asarray(preprocessing.get("mean", [0, 0, 0]), dtype=np.float32)
    std = np.asarray(preprocessing.get("std", [1, 1, 1]), dtype=np.float32)
    return np.ascontiguousarray(((resized - mean) / std).transpose(2, 0, 1)[None])


def semantic_classes(logits: np.ndarray, width: int, height: int) -> np.ndarray:
    """(C, S, S) logits -> (H, W) uint8 classes; 0 is background and k + 1 the k-th model class."""
    if logits.shape[1:] == (height, width):
        return np.argmax(np.asarray(logits, dtype=np.float32), axis=0).astype(np.uint8)
    planes = [cv2.resize(np.asarray(plane, dtype=np.float32), (width, height), interpolation=cv2.INTER_LINEAR)
              for plane in logits]
    return np.argmax(np.stack(planes), axis=0).astype(np.uint8)


class RuntimeModel:
    def __init__(self, params: dict):
        import onnxruntime as ort

        model = resolve(params["model_id"])
        with Path(model.path).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != model.sha256 or digest != params["_model"]["sha256"]:
            raise UserError("模型校验值不匹配", "model_hash_mismatch")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.qc = []
        self.fallback_reason = params.get("_device_fallback_reason")
        wants_cuda = params.get("device", "cpu") == "cuda:0"
        use_cuda = wants_cuda
        if wants_cuda:
            cuda = initialize_cuda()
            use_cuda = cuda["ready"] and "CUDAExecutionProvider" in ort.get_available_providers()
            if not use_cuda:
                self.fallback_reason = cuda.get("reason") or "CUDA 运行环境不可用，已回退 CPU"
            options.enable_profiling = True
            options.profile_file_prefix = params.get("_profile_prefix") or str(
                Path(tempfile.gettempdir()) / "yzpt-legacy-ort")
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if use_cuda else ["CPUExecutionProvider"]
        try:
            self.session = ort.InferenceSession(model.path, sess_options=options, providers=providers)
        except Exception:
            if not use_cuda:
                raise
            self.session = ort.InferenceSession(model.path, sess_options=options,
                                                providers=["CPUExecutionProvider"])
            use_cuda = False
            self.fallback_reason = "CUDA 模型初始化失败，已回退 CPU"
        if use_cuda and "CUDAExecutionProvider" not in self.session.get_providers():
            use_cuda = False
            self.fallback_reason = "CUDA 提供程序不可用，已回退 CPU"
        if self.fallback_reason:
            self.qc.append("cuda_fallback_cpu")
        self.profile_enabled = wants_cuda
        self.using_cuda = use_cuda
        self.model_path = model.path
        self.profile_prefix = options.profile_file_prefix if wants_cuda else ""
        self.input = self.session.get_inputs()[0].name
        manifest = (params["_model"] if params.get("algorithm") == "semantic_coverage"
                    else model.model_dump(exclude={"path", "scope", "available"}))
        self.params, self.classes = params, manifest["classes"]
        self.preprocessing = manifest["preprocessing"]
        self.model = manifest | {
            "provider": "CUDAExecutionProvider" if use_cuda else "CPUExecutionProvider",
            "device": "cuda:0" if use_cuda else "cpu", "requested_device": params.get("_requested_device", params.get("device", "cpu")),
            "providers": self.session.get_providers(), "fallback_reason": self.fallback_reason,
            "onnxruntime": ort.__version__}

    def execute(self, tensor: np.ndarray) -> np.ndarray:
        try:
            return self.session.run(None, {self.input: tensor})[0]
        except Exception:
            if not self.using_cuda:
                raise
            import onnxruntime as ort
            from loguru import logger

            logger.exception("CUDA legacy model inference failed; retrying the same tensor on CPU")
            if self.profile_enabled:
                self.session.end_profiling()
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            options.enable_profiling = self.profile_enabled
            if self.profile_enabled:
                options.profile_file_prefix = self.profile_prefix + "-cpu-fallback"
            self.session = ort.InferenceSession(self.model_path, sess_options=options,
                                                providers=["CPUExecutionProvider"])
            self.using_cuda = False
            self.fallback_reason = "CUDA 推理失败，已回退 CPU"
            if "cuda_fallback_cpu" not in self.qc:
                self.qc.append("cuda_fallback_cpu")
            self.model.update(provider="CPUExecutionProvider", device="cpu",
                              providers=self.session.get_providers(), fallback_reason=self.fallback_reason)
            return self.session.run(None, {self.input: tensor})[0]

    def finish(self) -> Path | None:
        if not self.profile_enabled:
            return None
        path = Path(self.session.end_profiling())
        counts = {}
        for event in json.loads(path.read_text(encoding="utf-8")):
            provider = event.get("args", {}).get("provider")
            if provider:
                counts[provider] = counts.get(provider, 0) + 1
        self.model["executed_nodes_by_provider"] = counts
        actual_cuda = bool(counts.get("CUDAExecutionProvider"))
        self.model["provider"] = "CUDAExecutionProvider" if actual_cuda else "CPUExecutionProvider"
        self.model["device"] = "cuda:0" if actual_cuda else "cpu"
        if not actual_cuda and "cuda_fallback_cpu" not in self.qc:
            self.qc.append("cuda_fallback_cpu")
            self.model["fallback_reason"] = "CUDA 节点未执行，已使用 CPU"
        return path

    def detect(self, source, extent, polygon, feature, indexes: list[int], progress) -> tuple[list[dict], list[dict]]:
        candidates, scales = [], []
        size = int(self.preprocessing.get("size") or self.params["_model"]["input_size"][0])
        blocks = tiled_windows(extent, size, int(size * 0.8))
        for step, window in enumerate(blocks):
            raw = source.read(indexes, window=window, masked=True)
            valid = ~np.ma.getmaskarray(raw).any(axis=0) & np.isfinite(raw.data).all(axis=0)
            if not valid.any():
                continue
            image, scaling = to_rgb(raw.filled(0), valid)
            scales.append(scaling | {"window": [int(window.col_off), int(window.row_off),
                                                int(window.width), int(window.height)]})
            blob, ratio, dx, dy = letterbox(image, size)
            output = self.execute(blob)
            for row in decode(output, self.classes, ratio, dx, dy, int(window.width),
                              int(window.height), self.params["confidence"],
                              self.preprocessing.get("output")):
                x, y, width, height = row["box"]
                cx, cy = x + width / 2, y + height / 2
                if not valid[min(int(cy), int(window.height) - 1), min(int(cx), int(window.width) - 1)]:
                    continue
                point = source.transform * (cx + window.col_off, cy + window.row_off)
                if not polygon.contains(Point(point)):
                    continue
                row["box"] = [x + window.col_off, y + window.row_off, width, height]
                candidates.append(row)
            progress((step + 1) / len(blocks), "分块模型推理")
        selected = nms(candidates, self.params["confidence"], self.params["iou"])
        features = []
        for row in selected:
            x, y, width, height = row["box"]
            geometry = Polygon([source.transform * point for point in [
                (x, y), (x + width, y), (x + width, y + height), (x, y + height)]])
            features.append({"type": "Feature", "geometry": mapping(geometry), "properties": {
                "plot_id": str(feature["id"]), "plot_code": feature["properties"]["plot_code"],
                "class_id": row["class_id"], "class_name": row["class_name"],
                "confidence": row["confidence"], "model_id": self.params["model_id"]}})
        return features, scales

    def classify(self, image: np.ndarray) -> tuple[str, list[dict], dict]:
        tensor = classification_tensor(image, self.preprocessing)
        output = np.asarray(self.execute(tensor)).reshape(-1)
        if len(output) != len(self.classes) or not np.isfinite(output).all():
            raise UserError("分类模型输出无效", "invalid_classification_result")
        if self.preprocessing.get("output") == "probabilities":
            probabilities = output
        else:
            probabilities = np.exp(output - output.max())
            probabilities /= probabilities.sum()
        if np.any(probabilities < 0) or abs(float(probabilities.sum()) - 1) > 0.001:
            raise UserError("分类概率无效", "invalid_classification_result")
        classes = [{"class_id": index, "label": label, "probability": float(probabilities[index])}
                   for index, label in enumerate(self.classes)]
        chosen = int(probabilities.argmax())
        return self.classes[chosen], classes, {"class_id": chosen,
                                             "confidence": float(probabilities[chosen])}
