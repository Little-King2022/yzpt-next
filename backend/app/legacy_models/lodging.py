from __future__ import annotations

import numpy as np
from scipy.ndimage import zoom


def grayscale_threshold(rgb: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray, dict]:
    """Preserve the legacy grayscale/downsample/2×2 median/zoom/mean-threshold method."""
    if min(rgb.shape[:2]) < 4:
        raise ValueError("灰度阈值法的输入窗口至少为 4×4 像元")
    gray = 0.2989 * rgb[:, :, 0] + 0.5870 * rgb[:, :, 1] + 0.1140 * rgb[:, :, 2]
    downsampled = gray[0:-1:2, 0:-1:2].astype("float32")
    filtered = np.zeros_like(downsampled)
    patches = np.lib.stride_tricks.sliding_window_view(downsampled, (2, 2))
    # The original loop writes at [row + 1, col + 1] and keeps the first row/column zero.
    filtered[1:, 1:] = np.median(patches, axis=(-2, -1))
    upsampled = zoom(filtered, (2, 2), order=1)
    height, width = upsampled.shape
    eligible = valid[:height, :width]
    threshold = float(upsampled[eligible].mean()) if eligible.any() else 0
    mask = (upsampled > threshold).astype("uint8")
    return mask, eligible, {"threshold": threshold,
        "method": "legacy_lodging_grayscale_downsample2_median2_zoom2_mean_threshold",
        "threshold_population": "valid pixels in the current plot bounding window",
        "output_semantics": "brightness mask; not a validated lodging class or severity",
        "source_window_shape": list(rgb.shape[:2]), "output_shape": [height, width]}
