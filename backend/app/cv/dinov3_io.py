"""The DINOv3 tensor contract shared by the application and isolated runner."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image


def pixel_tensor(image: np.ndarray, preprocessing: dict) -> np.ndarray:
    size = preprocessing["size"]
    resample = {"bilinear": Image.Resampling.BILINEAR, "bicubic": Image.Resampling.BICUBIC}
    picture = Image.fromarray(image).resize((size, size), resample[preprocessing["interpolation"]])
    rgb = np.asarray(picture, dtype=np.float32) / 255.0
    mean = np.asarray(preprocessing["mean"], dtype=np.float32)
    std = np.asarray(preprocessing["std"], dtype=np.float32)
    return np.ascontiguousarray(((rgb - mean) / std).transpose(2, 0, 1))


def class_logits(output: np.ndarray, count: int) -> np.ndarray:
    logits = np.asarray(output, dtype=np.float32)
    if logits.shape != (1, count) or not np.isfinite(logits).all():
        raise ValueError("分类模型输出无效")
    return logits[0]


def cached_array(path: str | Path, shape: tuple[int, ...]) -> bool:
    try:
        array = np.load(path, allow_pickle=False, mmap_mode="r")
        return array.shape == shape and array.dtype == np.float32
    except (OSError, ValueError):
        return False
