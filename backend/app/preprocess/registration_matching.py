"""Generate measured tie points for affine registration of overlapping, textured images."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import cv2
import numpy as np
import rasterio
from rasterio.enums import ColorInterp, Resampling

from ..core import UserError


def _features(path: Path):
    with rasterio.open(path) as ds:
        shrink = max(1, max(ds.width, ds.height) / 1920)
        width, height = max(1, round(ds.width / shrink)), max(1, round(ds.height / shrink))
        indexes = [i for i in ds.indexes if ds.colorinterp[i - 1] != ColorInterp.alpha][:3]
        if min(width, height) < 64 or not indexes:
            raise UserError("影像尺寸或有效波段不足，请使用手动控制点", "registration_features")
        sample = ds.read(
            indexes,
            out_shape=(len(indexes), height, width),
            masked=True,
            resampling=Resampling.average,
            out_dtype="float32",
        )
        valid = (~np.ma.getmaskarray(sample) & np.isfinite(sample.data)).all(axis=0)
        channels = []
        if valid.any():
            for plane in sample.data:
                low, high = np.percentile(plane[valid], [1, 99])
                if high > low:
                    normalized = np.zeros((height, width), dtype="float32")
                    normalized[valid] = np.clip((plane[valid] - low) / (high - low), 0, 1)
                    channels.append(normalized)
        if not channels:
            raise UserError("影像缺少可匹配的纹理，请使用手动控制点", "registration_features")
        gray = (np.mean(channels, axis=0) * 255).astype("uint8")
        # Keep descriptors away from internal NoData edges, which can move independently of the scene.
        mask = cv2.erode(valid.astype("uint8"), np.ones((31, 31), dtype="uint8"))
        keypoints, descriptors = cv2.ORB_create(nfeatures=4500).detectAndCompute(gray, mask * 255)
        if descriptors is None or len(keypoints) < 12:
            raise UserError("有效特征点不足，请导入或拾取控制点", "registration_features")
        grid = ds.transform @ ds.transform.scale(ds.width / width, ds.height / height)
        return keypoints, descriptors, grid, gray, valid.astype("uint8")


def _ratio_matches(query, train):
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    matches = {}
    for pair in matcher.knnMatch(query, train, k=2):
        if len(pair) == 2:
            first, second = pair
            if first.distance < 0.75 * second.distance:
                matches[first.queryIdx] = first
    return matches


def _peak_offset(left: float, peak: float, right: float) -> float:
    curvature = left + right - 2 * peak
    return float((left - right) / (2 * curvature)) if curvature < -1e-6 else 0.0


def _refined_targets(source, target, moving_image, fixed_image, moving_mask, fixed_mask, affine):
    """Measure local displacement around the coarse affine prediction in the reference view."""
    size = (fixed_image.shape[1], fixed_image.shape[0])
    warped = cv2.warpAffine(moving_image, affine, size, flags=cv2.INTER_LINEAR)
    mask = cv2.warpAffine(moving_mask * 255, affine, size, flags=cv2.INTER_LINEAR)
    predicted = source @ affine[:, :2].T + affine[:, 2]
    radius, search = 10, 4
    margin = radius + search
    measured_src, measured_dst = [], []
    for i, xy in enumerate(predicted):
        cx, cy = np.rint(xy).astype(int)
        if cx < margin or cy < margin or cx + margin >= size[0] or cy + margin >= size[1]:
            continue
        patch_area = np.s_[cy - radius : cy + radius + 1, cx - radius : cx + radius + 1]
        search_area = np.s_[cy - margin : cy + margin + 1, cx - margin : cx + margin + 1]
        patch = warped[patch_area]
        if (
            not (mask[patch_area] == 255).all()
            or not fixed_mask[search_area].all()
            or patch.std() < 2
        ):
            continue
        scores = cv2.matchTemplate(fixed_image[search_area], patch, cv2.TM_CCOEFF_NORMED)
        _, peak, _, (x, y) = cv2.minMaxLoc(scores)
        if peak < 0.8 or min(x, y) == 0 or max(x, y) == 2 * search:
            continue
        dx = x - search + _peak_offset(scores[y, x - 1], peak, scores[y, x + 1])
        dy = y - search + _peak_offset(scores[y - 1, x], peak, scores[y + 1, x])
        measured_src.append(source[i])
        measured_dst.append(xy + [dx, dy])
    minimum = max(12, len(source) // 3)
    if len(measured_src) >= minimum:
        src, dst = np.float32(measured_src), np.float32(measured_dst)
        _, accepted = cv2.estimateAffine2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=0.5)
        if accepted is not None:
            good = accepted.ravel().astype(bool)
            if np.count_nonzero(good) >= minimum and cv2.contourArea(
                cv2.convexHull(src[good])
            ) >= 0.6 * cv2.contourArea(cv2.convexHull(source)):
                return src[good], dst[good], int(np.count_nonzero(good))
    # Preserve robust feature ties when different seasons or sensors decorrelate the local texture.
    return source, target, 0


def match_points(paths: list[Path], progress: Callable) -> tuple[list[dict], dict]:
    features, descriptors, source_grid, moving, moving_mask = _features(paths[0])
    progress(0.3, "提取参考影像特征")
    reference, ref_descriptors, ref_grid, fixed, fixed_mask = _features(paths[1])
    source_size = (moving.shape[1], moving.shape[0])
    ref_size = (fixed.shape[1], fixed.shape[0])
    progress(0.6, "匹配同名点")
    forward = _ratio_matches(descriptors, ref_descriptors)
    reverse = _ratio_matches(ref_descriptors, descriptors)
    matches = sorted(
        (
            m
            for m in forward.values()
            if m.trainIdx in reverse and reverse[m.trainIdx].trainIdx == m.queryIdx
        ),
        key=lambda m: m.distance,
    )
    if len(matches) < 12:
        raise UserError("双向匹配不足，请检查影像重叠范围或使用手动控制点", "registration_matches")
    source = np.float32([features[m.queryIdx].pt for m in matches])
    target = np.float32([reference[m.trainIdx].pt for m in matches])
    affine, mask = cv2.estimateAffine2D(
        source,
        target,
        method=cv2.RANSAC,
        ransacReprojThreshold=2.5,
        maxIters=4000,
        confidence=0.995,
    )
    if affine is None or mask is None:
        raise UserError("未能拟合一致的位移，请使用手动控制点", "registration_inliers")
    inliers = np.flatnonzero(mask.ravel())
    if len(inliers) < 12 or len(inliers) < len(matches) * 0.5:
        raise UserError("匹配点的位移不一致，请使用手动控制点", "registration_inliers")
    for xy, size in ((source[inliers], source_size), (target[inliers], ref_size)):
        if cv2.contourArea(cv2.convexHull(xy)) < 0.02 * size[0] * size[1]:
            raise UserError("匹配点过于集中，请补充覆盖影像的手动控制点", "registration_coverage")
    selected = []
    cells: dict[tuple[int, int], int] = {}
    seen_source, seen_target = set(), set()
    for index in inliers:
        sx, sy = map(float, source[index])
        tx, ty = map(float, target[index])
        cell = int(sx * 8 / source_size[0]), int(sy * 8 / source_size[1])
        if cells.get(cell, 0) >= 4 or (sx, sy) in seen_source or (tx, ty) in seen_target:
            continue
        cells[cell] = cells.get(cell, 0) + 1
        seen_source.add((sx, sy))
        seen_target.add((tx, ty))
        selected.append(index)
    if len(selected) < 12:
        raise UserError("独立匹配点不足，请使用手动控制点", "registration_coverage")
    progress(0.8, "精化同名点位置")
    source_ties, reference_ties, refined_count = _refined_targets(
        source[selected],
        target[selected],
        moving,
        fixed,
        moving_mask,
        fixed_mask,
        affine,
    )
    points = []
    for (sx, sy), (tx, ty) in zip(source_ties.tolist(), reference_ties.tolist()):
        x, y = source_grid @ (sx + 0.5, sy + 0.5)
        u, v = ref_grid @ (tx + 0.5, ty + 0.5)
        points.append({"id": f"M{len(points) + 1}", "src_x": x, "src_y": y, "dst_x": u, "dst_y": v})
    progress(1, "已提取配准控制点")
    return points, {
        "algorithm": "ORB + mutual Hamming ratio + affine RANSAC",
        "opencv_version": cv2.__version__,
        "matches": len(matches),
        "inliers": len(inliers),
        "refinement": "affine-warped local ZNCC with quadratic peak" if refined_count else "none",
        "subpixel_refined_points": refined_count,
        "source_preview_size": source_size,
        "reference_preview_size": ref_size,
        "points": points,
    }
