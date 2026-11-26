"""Application ONNX decoding and scoring for labelled applicability probes."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import onnxruntime as ort

from ..core import UserError
from ..legacy_models.inference import classification_tensor, semantic_classes, semantic_tensor
from .dataset import semantic_label_map
from .dinov3_io import class_logits
from .jobs import cv2_rgb
from .runner import _confusion, semantic_metrics


class ProbeModel:
    def __init__(self, path: Path, task_type: str, classes: list[str], preprocessing: dict, family: str | None):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
        if len(self.session.get_inputs()) != 1 or len(self.session.get_outputs()) != 1:
            raise UserError("模型的 ONNX 输入或输出不兼容", "cv_probe_incompatible_model")
        self.name = self.session.get_inputs()[0].name
        self.task_type = task_type
        self.classes = classes
        self.preprocessing = preprocessing
        self.family = family

    def classification(self, rgb: np.ndarray) -> np.ndarray:
        tensor = classification_tensor(rgb, self.preprocessing)
        output = self.session.run(None, {self.name: tensor})[0]
        if self.family == "dinov3":
            scores = class_logits(output, len(self.classes))
        else:
            scores = np.asarray(output).reshape(-1)
            if scores.size != len(self.classes) or not np.isfinite(scores).all():
                raise UserError("分类模型输出无效", "invalid_classification_result")
        return np.argsort(-scores, kind="stable")

    def semantic(self, rgb: np.ndarray) -> np.ndarray:
        tensor = semantic_tensor(rgb, self.preprocessing)
        logits = np.asarray(self.session.run(None, {self.name: tensor})[0])
        if logits.ndim != 4 or logits.shape[:2] != (1, len(self.classes) + 1) or not np.isfinite(logits).all():
            raise UserError("语义分割模型输出无效", "cv_invalid_semantic_logits")
        return semantic_classes(logits[0], rgb.shape[1], rgb.shape[0])

    def score(self, root: Path, images: list[dict], classes: list[str], cancel) -> dict:
        semantic = self.task_type == "semantic_segmentation"
        mapping = [self.classes.index(label) + int(semantic) for label in classes]
        if semantic:
            mapping.insert(0, 0)
        permutation = np.asarray(mapping)
        confusion = np.zeros((len(mapping), len(mapping)), dtype=np.int64)
        top5 = 0
        seen = set()
        for image in images:
            if cancel is not None and cancel.is_set():
                raise UserError("已取消", "cancelled")
            rgb = cv2_rgb(root / image["blob"])
            if semantic:
                truth = semantic_label_map(root, image)
                predicted = self.semantic(rgb)
                seen.update(int(label) for label in np.unique(truth) if label > 0)
            else:
                truth = np.asarray([image["label"]])
                scores = self.classification(rgb)
                top5 += int(permutation[truth[0]] in scores[:5])
                predicted = scores[:1]
                seen.add(image["label"])
            confusion += _confusion(predicted, permutation[truth], len(mapping))
        if semantic:
            metrics = semantic_metrics(confusion, ["background", *self.classes])
        else:
            metrics = {"top1": float(np.trace(confusion) / confusion.sum()), "top5": top5 / len(images)}
        present = [classes[index - int(semantic)] for index in sorted(seen)]
        return {"metrics": metrics, "classes_present": present}
