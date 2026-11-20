# Note: comment line added on 2026-11-20 for local traceability (no code change).
"""Plot2Phenome flight-ground estimator and DSM-grid canopy height differences."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from typing import Callable

import numpy as np
import rasterio
from pyproj import CRS, Transformer
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.io import DatasetReader
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import calculate_default_transform, transform_geom
from rasterio.windows import Window
from shapely import intersects_xy
from shapely.geometry import MultiPoint, box, mapping, shape
from shapely.ops import unary_union

from ..core import UserError, inside
from . import file_hash, signature

UNIT_FACTORS = {"m": 1.0, "cm": 0.01, "mm": 0.001, "ft": 0.3048}


def band_unit(source: DatasetReader) -> str:
    unit = (source.units[0] or "").strip().lower()
    return {
        "metre": "m",
        "meter": "m",
        "meters": "m",
        "metres": "m",
        "foot": "ft",
        "feet": "ft",
    }.get(unit, unit)


def _xy(transform: rasterio.Affine, rows: np.ndarray | float, cols: np.ndarray | float) -> tuple:
    return transform * (cols + 0.5, rows + 0.5)


def _design(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    return np.stack([np.ones_like(u), u, v, u * u, u * v, v * v], axis=-1)

SEED_CLUSTER_MIN_SEPARATION_M = 0.5
SEED_CLUSTER_MIN_SHARE = 0.2
SEED_CLUSTER_MAX_VALLEY_RATIO = 0.25
SEED_CLUSTER_MIN_SEEDS = 20
SEED_CLUSTER_MIN_HULL_SHARE = 0.25


def _surface_value(surface: dict, x, y) -> np.ndarray:
    u = (np.asarray(x, dtype=float) - surface["center"][0]) / surface["scale"]
    v = (np.asarray(y, dtype=float) - surface["center"][1]) / surface["scale"]
    return _design(u, v) @ np.asarray(surface["coefficients"], dtype=float)


def _seed_ground_cluster(seeds: list[tuple[float, float, float]]):
    """分离过道种子中的裸土簇与冠层簇。

    冠层闭合后过道不再裸露，P10 取样会落到叶面而不是土壤，种子高程随之裂成两簇，
    光滑二次曲面无法同时拟合，残差会突破质检上限。此处只在分布确实双峰、低簇占比
    足够且低簇在空间上铺满过道时给出裸土簇，其余情况保持原样。
    """
    heights = np.asarray([seed[2] for seed in seeds], dtype=float)
    total = len(seeds)
    info = {
        "mode": "all",
        "seed_count_total": total,
        "ground_seed_count": total,
        "canopy_seed_count": 0,
        "cluster_separation_m": None,
        "cluster_split_z_m": None,
        "cluster_valley_ratio": None,
        "cluster_hull_share": None,
    }
    if total < 4 * SEED_CLUSTER_MIN_SEEDS:
        return list(seeds), list(seeds), info
    low, high = (float(value) for value in np.percentile(heights, [2, 98]))
    span = high - low
    if span < 2 * SEED_CLUSTER_MIN_SEPARATION_M:
        return list(seeds), list(seeds), info
    width = max(0.05, min(0.25, span / 60.0))
    edges = np.arange(low, high + width, width)
    counts, _ = np.histogram(heights, bins=edges)
    if counts.size < 5 or counts.max() == 0:
        return list(seeds), list(seeds), info
    peaks = [
        index for index in range(1, counts.size - 1)
        if counts[index] >= counts[index - 1] and counts[index] > counts[index + 1]
        and counts[index] >= 0.08 * counts.max()
    ]
    if len(peaks) < 2:
        return list(seeds), list(seeds), info
    all_hull = MultiPoint(np.column_stack([
        np.asarray([seed[0] for seed in seeds]), np.asarray([seed[1] for seed in seeds])
    ])).convex_hull.area
    candidates = []
    for left, right in zip(peaks, peaks[1:]):
        valley = int(np.argmin(counts[left + 1:right])) + left + 1
        ratio = float(counts[valley] / min(counts[left], counts[right]))
        if ratio > SEED_CLUSTER_MAX_VALLEY_RATIO:
            continue
        split = float((edges[valley] + edges[valley + 1]) / 2.0)
        below = [seed for seed in seeds if seed[2] <= split]
        above = [seed for seed in seeds if seed[2] > split]
        if len(below) < max(SEED_CLUSTER_MIN_SEEDS, int(SEED_CLUSTER_MIN_SHARE * total)):
            continue
        if len(above) < SEED_CLUSTER_MIN_SEEDS:
            continue
        separation = float(np.median([seed[2] for seed in above]) - np.median([seed[2] for seed in below]))
        if separation < SEED_CLUSTER_MIN_SEPARATION_M:
            continue
        hull = MultiPoint(np.column_stack([
            np.asarray([seed[0] for seed in below]), np.asarray([seed[1] for seed in below])
        ])).convex_hull.area
        share = float(hull / all_hull) if all_hull > 0 else 0.0
        if share < SEED_CLUSTER_MIN_HULL_SHARE:
            continue
        candidates.append((separation, split, below, above, ratio, share))
    if not candidates:
        return list(seeds), list(seeds), info
    separation, split, below, above, ratio, share = max(candidates, key=lambda item: item[0])
    info.update({
        "mode": "ground_cluster",
        "ground_seed_count": len(below),
        "canopy_seed_count": len(above),
        "cluster_separation_m": separation,
        "cluster_split_z_m": split,
        "cluster_valley_ratio": ratio,
        "cluster_hull_share": share,
    })
    return below, above, info


def _fit_ground(seeds: list[tuple[float, float, float]]) -> tuple[dict, dict]:
    """按标准流程拟合全部种子；质检未通过时改用裸土簇重试一次。

    只有标准拟合失败、且过道种子确实呈现裸土/冠层双峰时才回退，
    因此对原本就能通过的航次没有任何行为变化。
    """
    info = {
        "mode": "all",
        "seed_count_total": len(seeds),
        "ground_seed_count": len(seeds),
        "canopy_seed_count": 0,
        "cluster_separation_m": None,
        "cluster_split_z_m": None,
        "cluster_valley_ratio": None,
        "cluster_hull_share": None,
    }
    try:
        return _fit(seeds), info
    except UserError as original:
        below, above, cluster = _seed_ground_cluster(seeds)
        if cluster["mode"] != "ground_cluster":
            raise original
        surface = _fit(below, cluster)
        offset = np.asarray([seed[2] for seed in above]) - _surface_value(
            surface, [seed[0] for seed in above], [seed[1] for seed in above]
        )
        if float(np.median(offset)) <= 0:
            raise original
        return surface, cluster


def _fit(seeds: list[tuple[float, float, float]], context: dict | None = None) -> dict:
    error = UserError("可用地面种子不足或分布过窄，请提供裸土 DTM", "insufficient_ground")
    if len(seeds) < 7:
        raise error
    x, y, z = np.asarray(seeds).T
    cx, cy = x.mean(), y.mean()
    scale = np.sqrt(np.mean((x - cx) ** 2 + (y - cy) ** 2))
    if scale < 1e-6:
        raise error
    design = _design((x - cx) / scale, (y - cy) / scale)
    keep = np.ones(len(z), dtype=bool)
    for iteration in range(6):
        a = design[keep]
        if len(a) < 7 or np.linalg.matrix_rank(a) < 6:
            raise error
        penalty = np.diag([0.0, 0.0, 0.0, 1.0, 1.0, 1.0]) * 0.16 * len(a)
        coef = np.linalg.solve(a.T @ a + penalty, a.T @ z[keep])
        residual = z - design @ coef
        median = np.median(residual[keep])
        sigma = 1.4826 * np.median(np.abs(residual[keep] - median)) + 1e-9
        updated = np.abs(residual - median) < 2.5 * sigma
        if iteration == 5 or np.array_equal(updated, keep):
            break
        keep = updated
    rmse = float(np.sqrt(np.mean(residual[keep] ** 2)))
    slope = float(np.degrees(np.arctan(np.hypot(*coef[1:3]) / scale)))
    if slope > 8 or rmse > 0.30 or keep.mean() < 0.5:
        note = ""
        if context and context.get("mode") == "ground_cluster":
            note = (f"；过道种子受冠层污染（裸土簇 {context['ground_seed_count']}/"
                    f"{context['seed_count_total']} 个，冠层簇高出 "
                    f"{context['cluster_separation_m']:.2f} m）")
        raise UserError(
            f"地面拟合未通过质检（坡度 {slope:.1f}°，残差 {rmse:.2f} m，"
            f"内点 {keep.sum()}/{len(z)}）{note}，请提供裸土 DTM 或在冠层闭合前采集 DSM",
            "ground_fit_failed",
        )
    hull = MultiPoint(np.column_stack([x[keep], y[keep]])).convex_hull
    return {
        "center": [cx, cy],
        "scale": scale,
        "coefficients": coef.tolist(),
        "seed_count": len(z),
        "inlier_count": int(keep.sum()),
        "rmse_m": rmse,
        "slope_deg": slope,
        "support": mapping(hull),
    }


def flight_ground(source: DatasetReader, layout: dict, factor: float,
                  progress: Callable[[float, str], None]) -> dict:
    horizontal = CRS.from_user_input(source.crs).to_2d()
    center = source.transform * (source.width / 2, source.height / 2)
    lon, lat = Transformer.from_crs(horizontal, 4326, always_xy=True).transform(*center)
    metric = f"EPSG:{(32600 if lat >= 0 else 32700) + min(60, max(1, int((lon + 180) // 6) + 1))}"
    plots = unary_union(
        [shape(transform_geom(layout["crs"], metric, geom)) for geom in layout["geometries"]]
    )
    transform, width, height = calculate_default_transform(
        horizontal, metric, source.width, source.height, *source.bounds
    )
    raster_bounds = rasterio.transform.array_bounds(height, width, transform)
    footprint = plots.convex_hull.buffer(2).intersection(box(*raster_bounds))
    background = footprint.difference(plots.buffer(0.5))
    if background.is_empty or background.area <= 0:
        raise UserError("小区周边没有可用的地面范围", "insufficient_ground")
    # Align tile boundaries to seed cells. Never manufacture seed density by upsampling.
    native_resolution = max(abs(transform.a), abs(transform.e))
    side = min(32, int(1.5 / native_resolution))
    if side < 4:
        raise UserError("DSM 分辨率不足以提取过道地面种子，请提供裸土 DTM", "insufficient_ground")
    resolution = 1.5 / side
    left, bottom, right, top = background.bounds
    nx, ny = int(np.ceil((right - left) / 1.5)), int(np.ceil((top - bottom) / 1.5))
    seeds = []
    # Horizontal-only transforms preserve the source's vertical reference.
    with WarpedVRT(
        source,
        src_crs=horizontal,
        crs=metric,
        width=nx * side,
        height=ny * side,
        transform=from_origin(left, top, resolution, resolution),
        dtype="float64",
        nodata=np.nan,
    ) as grid:
        for j in range(0, ny, 32):
            for i in range(0, nx, 32):
                w, h = min(32, nx - i) * side, min(32, ny - j) * side
                window = Window(i * side, j * side, w, h)
                tr = grid.window_transform(window)
                tile = background.intersection(box(*grid.window_bounds(window)))
                if tile.is_empty:
                    continue
                mask = geometry_mask([mapping(tile)], (h, w), tr, invert=True)
                z = grid.read(1, window=window, masked=True).filled(np.nan)
                z = (z * source.scales[0] + source.offsets[0]) * factor
                mask &= np.isfinite(z)
                for row in range(0, h, side):
                    for col in range(0, w, side):
                        r, c = np.where(mask[row : row + side, col : col + side])
                        if len(r) < 15:
                            continue
                        r, c = r + row, c + col
                        values = z[r, c]
                        low = values <= np.percentile(values, 10)
                        x, y = _xy(tr, r[low].mean(), c[low].mean())
                        seeds.append((x, y, values[low].mean()))
            progress(0.02 + 0.03 * min(ny, j + 32) / ny, "拟合过道地面")
    surface, selection = _fit_ground(seeds)
    return surface | {
        "crs": metric,
        "cell_m": 1.5,
        "buffer_m": 0.5,
        "ridge": 0.16,
        "seed_percentile": 10,
        "seed_min_pixels": 15,
        "seed_selection": selection,
    }


class HeightReference:
    def __init__(self, stack: ExitStack, root: Path, source: DatasetReader, params: dict,
                 progress: Callable[[float, str], None]) -> None:
        self.config = params["_height"]
        self.factor = UNIT_FACTORS[self.config["dsm_unit"]]
        self.dtm = None
        self.evidence = {k: v for k, v in self.config.items() if k != "layout"}
        if self.config["method"] == "dtm":
            reference = self.config["dtm"]
            self.path = inside(root, reference["path_rel"])
            self.check_input()
            original = stack.enter_context(rasterio.open(self.path))
            self.dtm = stack.enter_context(
                WarpedVRT(
                    original,
                    src_crs=CRS.from_user_input(original.crs).to_2d(),
                    crs=CRS.from_user_input(source.crs).to_2d(),
                    transform=source.transform,
                    width=source.width,
                    height=source.height,
                    dtype="float64",
                    resampling=Resampling.bilinear,
                    nodata=np.nan,
                )
            )
            self.dtm_scale, self.dtm_offset = original.scales[0], original.offsets[0]
            self.evidence["dtm_sha256"] = file_hash(self.path)
        else:
            self.surface = flight_ground(source, self.config["layout"], self.factor, progress)
            self.project = Transformer.from_crs(
                CRS.from_user_input(source.crs).to_2d(), self.surface["crs"], always_xy=True
            )
            self.hull = shape(self.surface["support"])
            self.evidence["surface"] = self.surface

    def check_input(self) -> None:
        if self.config["method"] == "dtm" and (
            signature(self.path) != self.config["dtm"]["dependency"]["file"]
        ):
            raise UserError("裸土 DTM 在提交后发生变化", "input_changed", 409)

    def subtract(self, source: DatasetReader, window: Window, elevation: np.ndarray) -> np.ndarray:
        if self.dtm is not None:
            values = self.dtm.read(1, window=window, masked=True).filled(np.nan)
            ground = (values * self.dtm_scale + self.dtm_offset) * UNIT_FACTORS[
                self.config["dtm"]["unit"]
            ]
        else:
            rows, cols = np.indices(elevation.shape)
            x, y = self.project.transform(*_xy(source.window_transform(window), rows, cols))
            cx, cy = self.surface["center"]
            scale = self.surface["scale"]
            ground = _design((x - cx) / scale, (y - cy) / scale) @ self.surface["coefficients"]
            ground[~intersects_xy(self.hull, x, y)] = np.nan
        return elevation * self.factor - ground
