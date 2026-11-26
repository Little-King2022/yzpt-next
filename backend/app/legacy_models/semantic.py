"""Windowed semantic inference and source-grid measurements for project RGB rasters."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from colorsys import hsv_to_rgb
from contextlib import ExitStack
from functools import lru_cache
from hashlib import sha256
from math import ceil, hypot
from pathlib import Path

import numpy as np
import rasterio
from pyproj import CRS, Transformer
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.io import DatasetReader
from rasterio.warp import transform_bounds, transform_geom
from rasterio.windows import Window
from shapely import STRtree
from shapely.affinity import affine_transform
from shapely.geometry import Polygon, shape

from ..core import UserError, inside, now, uid
from ..model_library import ModelAddin
from ..phenotyping import file_hash, signature
from ..plot_dependencies import sampling_dependency
from .inference import RuntimeModel, semantic_classes, semantic_tensor, to_rgb

BLOCK_SIZE = 256
NODATA = 255
VERSION = "1.0.0"


def supports_model(model: ModelAddin) -> bool:
    size = model.preprocessing.get("size")
    return (
        model.available
        and model.status == "registered"
        and model.task == "semantic_segmentation"
        and model.runtime == "onnx"
        and model.preprocessing.get("output") == "semantic_logits"
        and type(size) is int
        and size >= 2
        and model.input_size == [size, size]
        and 0 < len(model.classes) < NODATA
    )


def _footprint(transform: rasterio.Affine, width: int, height: int) -> Polygon:
    return Polygon(
        [transform @ point for point in ((0, 0), (width, 0), (width, height), (0, height))]
    )


def _gsd(source: DatasetReader, manifest: dict) -> dict:
    """Define one inference grid, aligned to the source axes, across every tile and plot."""
    crs = CRS.from_wkt(source.crs.to_wkt())
    center = (source.width / 2, source.height / 2)
    metres = None
    reference = None
    if crs.is_projected:
        reference = "projected_grid"
        axes = crs.axis_info[:2]
        x_unit, y_unit = (axis.unit_conversion_factor for axis in axes)
        affine = source.transform
        native = (
            hypot(affine.a * x_unit, affine.d * y_unit),
            hypot(affine.b * x_unit, affine.e * y_unit),
        )
        if all(axis.unit_name.lower().endswith(("metre", "meter")) for axis in axes):
            metres = abs(affine.determinant) * x_unit * y_unit
    elif crs.is_geographic:
        reference = "geodesic_at_raster_center"
        transform = Transformer.from_crs(crs, crs.geodetic_crs.to_2d(), always_xy=True)
        col, row = center
        x, y = transform.transform(*(source.transform @ center))
        geod = crs.get_geod()
        native = tuple(
            geod.inv(x, y, *transform.transform(*(source.transform @ point)))[2]
            for point in ((col + 1, row), (col, row + 1))
        )
    else:
        native = None
    requested = manifest.get("training_gsd_cm")
    if requested is None:
        # Older releases can describe a fixed GSD with a degenerate applicability range.
        bounds = manifest["applicability"].get("gsd_cm")
        if isinstance(bounds, list) and len(bounds) == 2 and bounds[0] == bounds[1]:
            if isinstance(bounds[0], (int, float)) and np.isfinite(bounds[0]) and bounds[0] > 0:
                requested = bounds[0]
    if native and not all(np.isfinite(n) and n > 0 for n in native):
        native = None
    dimensions = (source.width, source.height)
    working = dimensions
    if requested is not None:
        if native is None:
            raise UserError("无法从影像坐标系计算地面分辨率", "unknown_source_gsd")
        sizes = [n * (100 * gsd) / requested for n, gsd in zip(dimensions, native, strict=True)]
        if not all(np.isfinite(size) and size < 2**52 for size in sizes):
            raise UserError("训练 GSD 过小，无法换算当前影像的推理网格", "invalid_training_gsd")
        working = tuple(max(1, round(size)) for size in sizes)
    ratios = tuple(n / work for n, work in zip(dimensions, working, strict=True))
    return {
        "training_gsd_cm": requested,
        "source_gsd_cm": [100 * n for n in native] if native else None,
        "inference_gsd_cm": [100 * n * ratio for n, ratio in zip(native, ratios, strict=True)]
        if native
        else None,
        "inference_size": list(working),
        "source_pixels_per_inference_pixel": list(ratios),
        "gsd_reference": reference,
        "reference_source_pixel": list(center),
        "resampled": working != dimensions,
        "input_resampling": "bilinear",
        "output_resampling": "nearest",
        "metric_pixel_area_m2": metres,
    }


def _tile_starts(pixels: np.ndarray, dimension: int, size: int, stride: int) -> np.ndarray:
    last = max(0, ceil((dimension - size) / stride))
    primary = np.minimum(pixels // stride, last) * stride
    previous = primary - stride
    overlaps = (previous >= 0) & (pixels < previous + size)
    return np.union1d(primary, previous[overlaps])


class _Inference:
    def __init__(
        self,
        source: DatasetReader,
        indexes: list[int],
        runtime: RuntimeModel,
        grid: dict,
        overlap: float,
    ):
        self.source, self.indexes, self.runtime = source, indexes, runtime
        self.width, self.height = grid["inference_size"]
        self.rx, self.ry = grid["source_pixels_per_inference_pixel"]
        self.size = int(runtime.preprocessing["size"])
        self.channels = len(runtime.classes) + 1
        self.overlap = min(max(1, round(self.size * overlap)), self.size // 2)
        self.stride = self.size - self.overlap
        i = np.arange(self.size, dtype=np.float32)
        self.weight = np.minimum(1, np.minimum(i + 1, self.size - i) / max(self.overlap, 1))
        tile_bytes = self.size**2 * (4 * self.channels + 1)
        self.tile = lru_cache(maxsize=min(128, max(1, 64 * 1024**2 // tile_bytes)))(self._tile)

    def _tile(self, x: int, y: int) -> tuple[np.ndarray, np.ndarray] | None:
        width, height = min(self.size, self.width - x), min(self.size, self.height - y)
        raw = self.source.read(
            self.indexes,
            window=Window(x * self.rx, y * self.ry, width * self.rx, height * self.ry),
            out_shape=(3, height, width),
            masked=True,
            resampling=Resampling.bilinear,
        )
        valid = ~np.ma.getmaskarray(raw).any(axis=0) & np.isfinite(raw.data).all(axis=0)
        if not valid.any():
            return None
        rgb = np.full((self.size, self.size, 3), 114, dtype=np.uint8)
        rgb[:height, :width], _ = to_rgb(raw.data, valid)
        logits = self.runtime.execute(semantic_tensor(rgb, self.runtime.preprocessing))
        if (
            logits.shape != (1, self.channels, self.size, self.size)
            or not np.isfinite(logits).all()
        ):
            raise UserError("语义模型输出须为有效的全尺寸类别 logits", "invalid_semantic_result")
        return logits[0].astype(np.float32, copy=False), valid

    def classes(self, window: Window, eligible: np.ndarray) -> np.ndarray:
        height, width = eligible.shape
        x = np.minimum(
            self.width - 1, ((np.arange(width) + window.col_off + 0.5) / self.rx).astype(int)
        )
        y = np.minimum(
            self.height - 1, ((np.arange(height) + window.row_off + 0.5) / self.ry).astype(int)
        )
        blend = np.zeros((self.channels, height, width), dtype=np.float32)
        weights = np.zeros((height, width), dtype=np.float32)
        columns = _tile_starts(x, self.width, self.size, self.stride)
        for ty in _tile_starts(y, self.height, self.size, self.stride):
            r0, r1 = y.searchsorted((ty, ty + self.size))
            for tx in columns:
                c0, c1 = x.searchsorted((tx, tx + self.size))
                part = np.s_[r0:r1, c0:c1]
                if not eligible[part].any():
                    continue
                tile = self.tile(tx, ty)
                if tile is None:
                    continue
                logits, valid = tile
                rows, cols = y[r0:r1] - ty, x[c0:c1] - tx
                weight = self.weight[rows, None] * self.weight[cols] * valid[rows[:, None], cols]
                blend[:, r0:r1, c0:c1] += logits[:, rows[:, None], cols] * weight
                weights[part] += weight
        # Every class shares the weight sum, so division leaves the canonical argmax unchanged.
        classified = semantic_classes(blend, width, height)
        classified[~eligible | (weights == 0)] = NODATA
        return classified


def _measurements(
    params: dict,
    public: dict,
    model: dict,
    digest: str,
    source,
    footprints: list[dict],
    counts: np.ndarray,
    expected: np.ndarray,
    flags: list[list[str]],
) -> list[dict]:
    collection = params["_plots"]
    raster_scope = params["whole_raster"]
    features = [None] if raster_scope else collection["features"]
    area = public["semantic_sampling"]["metric_pixel_area_m2"]
    measurements = []
    for i, feature in enumerate(features):
        plot_id = "whole-raster" if feature is None else str(feature["id"])
        properties = {} if feature is None else feature["properties"]
        total = int(counts[i].sum())
        quality = [*flags[i], *public["semantic_sampling"]["qc"]]
        if total == 0 and "outside_raster" not in quality:
            quality.append("no_valid_pixels")
        if 0 < total < params["min_valid_pixels"]:
            quality.append("low_pixel_count")
        if total < expected[i] * 0.5:
            quality.append("high_invalid_fraction")
        dependency = (
            {}
            if feature is None
            else sampling_dependency(
                feature, collection["crs"], footprints[i], source.crs.to_string()
            )
        )
        common = {
            "observation_id": params["observation_id"],
            "experiment_id": params["_observation"]["parent_id"],
            "observed_at": params["_observation"]["data"]["observed_at"],
            "plot_id": plot_id,
            "plot_code": properties.get("plot_code", "整幅影像"),
            "plot_properties": properties,
            "sampling_scope": "raster" if raster_scope else "plot",
            "value_text": None,
            "min": None,
            "max": None,
            "std": None,
            "count": total,
            "valid_pixel_count": total,
            "vegetation_pixel_count": None,
            "qc": quality,
            "job_id": params["_job_id"],
            "algorithm_run_id": "legacy:" + params["_job_id"],
            "algorithm_version": VERSION,
            "plot_revision": collection["revision"],
            "dataset_id": params["dataset_id"],
            "input_sha256": digest,
            "params": public,
            "model": model,
            "input_resolution": list(source.res),
            "input_crs": source.crs.to_string(),
            "source_dependency": params["_source_dependency"],
            **dependency,
        }
        for class_id, (label, pixels) in enumerate(
            zip(["背景", *model["classes"]], counts[i], strict=True)
        ):
            quantities = [("coverage", "%", "覆盖度", 100 * int(pixels) / total if total else None)]
            if class_id > 0 and area is not None:
                quantities.append(("area", "m²", "面积", int(pixels) * area if total else None))
            for quantity, unit, title, value in quantities:
                trait = f"semantic_{quantity}:{class_id}"
                identifier = sha256(f"{params['_job_id']}:{plot_id}:{trait}".encode()).hexdigest()
                measurements.append(
                    common
                    | {
                        "id": identifier,
                        "trait": trait,
                        "trait_label": f"{label} · {title}",
                        "unit": unit,
                        "value": value,
                        "mean": value,
                        "class_id": class_id,
                        "class_label": label,
                        "class_pixel_count": int(pixels),
                    }
                )
    return measurements


def _dataset(
    path: Path,
    source: DatasetReader,
    params: dict,
    algorithm_run: dict,
    colors: dict[int, tuple],
    overviews: list[int],
) -> dict:
    return {
        "id": uid(),
        "kind": "raster",
        "name": "语义类别 · " + algorithm_run["model"]["name"],
        "format": "GeoTIFF",
        "role": "derived",
        "observation_id": params["observation_id"],
        "path_rel": f"rasters/semantic-{params['_job_id']}.tif",
        "crs": source.crs.to_string(),
        "bbox": list(transform_bounds(source.crs, "EPSG:4326", *source.bounds)),
        "size_bytes": path.stat().st_size,
        "style": {"bands": [1], "visible": True, "opacity": 1, "semantic_background_visible": False},
        "meta": {
            "data_role": "semantic_class_mask",
            "width": source.width,
            "height": source.height,
            "count": 1,
            "dtype": "uint8",
            "resolution": list(source.res),
            "nodata": NODATA,
            "bands": [{"index": 1, "name": "语义类别"}],
            "classes": ["背景", *algorithm_run["model"]["classes"]],
            "class_colors": [
                "#%02x%02x%02x" % color[:3] for i, color in colors.items() if i != NODATA
            ],
            "overviews": overviews,
            "provenance": {
                key: algorithm_run[key]
                for key in ("job_id", "model", "input_snapshot", "plot_revision", "params")
            }
            | {"algorithm_run_id": algorithm_run["id"]},
        },
    }


def _block_bands(
    ranges: list[tuple[int, int, int, int]],
) -> Iterator[tuple[int, int, list[tuple[int, int]]]]:
    """Sweep the block-row extents and merge touched columns, including sparse plot selections."""
    events: dict[int, list[tuple[int, bool]]] = {}
    for index, (_, top, _, bottom) in enumerate(ranges):
        events.setdefault(top, []).append((index, True))
        events.setdefault(bottom, []).append((index, False))
    active: set[int] = set()
    rows = sorted(events)
    for top, bottom in zip(rows, rows[1:]):
        for index, entering in events[top]:
            if entering:
                active.add(index)
            else:
                active.remove(index)
        spans: list[tuple[int, int]] = []
        for left, right in sorted((ranges[i][0], ranges[i][2]) for i in active):
            if spans and left <= spans[-1][1]:
                spans[-1] = (spans[-1][0], max(spans[-1][1], right))
            else:
                spans.append((left, right))
        if spans:
            yield top, bottom, spans


def run(root: Path, params: dict, progress: Callable[[float, str], None]) -> dict:
    from . import write_evidence

    path = inside(root, params["_input"]["path_rel"])
    if signature(path) != params["_input"]["file_signature"]:
        raise UserError("输入影像在提交后发生变化", "input_changed", 409)
    progress(0.01, "校验语义覆盖输入")
    digest = file_hash(path)
    job_id = params["_job_id"]
    staging = inside(root, f"cache/{job_id}/legacy-models")
    staging.mkdir(parents=True, exist_ok=True)
    runtime = RuntimeModel(params | {"_profile_prefix": str(staging / "ort-profile")})
    collection = params["_plots"]
    public = {key: value for key, value in params.items() if not key.startswith("_")}
    result: dict = {"datasets": [], "files": [], "staged": {}}
    class_path = staging / "classes.tif"
    with rasterio.open(path) as source, ExitStack() as stack:
        whole = params["whole_raster"]
        footprint = _footprint(source.transform, source.width, source.height)
        geometries = [
            transform_geom(collection["crs"], source.crs, feature["geometry"])
            for feature in collection["features"]
        ]
        polygons = [shape(geometry) for geometry in geometries] if not whole else [footprint]
        tree = STRtree(polygons)
        # Clip plot bounds in pixel space, keeping coordinates aligned to GeoTIFF blocks.
        inverse = ~source.transform
        extents = [
            affine_transform(
                polygon.intersection(footprint),
                [inverse.a, inverse.b, inverse.d, inverse.e, inverse.c, inverse.f],
            ).bounds
            for polygon in polygons
        ]
        ranges = [
            (
                max(0, int(x0) // BLOCK_SIZE),
                max(0, int(y0) // BLOCK_SIZE),
                min(ceil(source.width / BLOCK_SIZE), ceil(x1 / BLOCK_SIZE)),
                min(ceil(source.height / BLOCK_SIZE), ceil(y1 / BLOCK_SIZE)),
            )
            for x0, y0, x1, y1 in extents
            if np.isfinite(x0 + y0 + x1 + y1)
        ]
        bands = list(
            _block_bands(
                [
                    (left, top, right, bottom)
                    for left, top, right, bottom in ranges
                    if left < right and top < bottom
                ]
            )
        )
        grid = _gsd(source, params["_model"])
        indexes = [params["band_map"][role] for role in ("red", "green", "blue")]
        inference = _Inference(source, indexes, runtime, grid, params["tile_overlap"])
        counts = np.zeros((len(polygons), inference.channels), dtype=np.int64)
        expected = np.zeros(len(polygons), dtype=np.int64)
        raster_outline = footprint.buffer(min(source.res) * 1e-7)
        flags = [
            ["outside_raster"]
            if polygon.disjoint(footprint)
            else ([] if raster_outline.covers(polygon) else ["partial_raster_coverage"])
            for polygon in polygons
        ]
        target = None
        if params["class_raster"]:
            colors = {
                i: (*[round(255 * c) for c in hsv_to_rgb((i * 0.61803399) % 1, 0.78, 0.94)], 255)
                for i in range(1, inference.channels)
            }
            colors = {0: (85, 92, 104, 255), **colors, NODATA: (0, 0, 0, 0)}
            target = stack.enter_context(
                rasterio.open(
                    class_path,
                    "w",
                    driver="GTiff",
                    width=source.width,
                    height=source.height,
                    count=1,
                    dtype="uint8",
                    crs=source.crs,
                    transform=source.transform,
                    nodata=NODATA,
                    tiled=True,
                    blockxsize=BLOCK_SIZE,
                    blockysize=BLOCK_SIZE,
                    compress="deflate",
                    SPARSE_OK=True,
                    BIGTIFF="IF_SAFER",
                )
            )
            target.write_colormap(1, colors)

        total_blocks = sum(
            (bottom - top) * sum(right - left for left, right in spans)
            for top, bottom, spans in bands
        )
        processed = 0
        for by, spans in ((by, spans) for top, bottom, spans in bands for by in range(top, bottom)):
            for bx in (bx for left, right in spans for bx in range(left, right)):
                processed += 1
                x, y = bx * BLOCK_SIZE, by * BLOCK_SIZE
                width, height = (
                    min(BLOCK_SIZE, source.width - x),
                    min(BLOCK_SIZE, source.height - y),
                )
                window = Window(x, y, width, height)
                affine = source.window_transform(window)
                candidates = (
                    [0]
                    if whole
                    else tree.query(_footprint(affine, width, height), predicate="intersects")
                )
                if len(candidates):
                    union = np.zeros((height, width), dtype=bool)
                    for i in candidates:
                        union |= (
                            True
                            if whole
                            else geometry_mask([geometries[i]], union.shape, affine, invert=True)
                        )
                    raw = source.read(indexes, window=window, masked=True)
                    eligible = (
                        union
                        & ~np.ma.getmaskarray(raw).any(axis=0)
                        & np.isfinite(raw.data).all(axis=0)
                    )
                    if eligible.any():
                        classified = inference.classes(window, eligible)
                        if target is not None:
                            target.write(classified, 1, window=window)
                    else:
                        classified = np.full(union.shape, NODATA, dtype=np.uint8)
                    for i in candidates:
                        within = (
                            union
                            if whole
                            else geometry_mask([geometries[i]], union.shape, affine, invert=True)
                        )
                        expected[i] += within.sum()
                        values = classified[within & (classified != NODATA)]
                        counts[i] += np.bincount(values, minlength=inference.channels)
                if processed % max(1, total_blocks // 100) == 0:
                    progress(0.05 + 0.87 * processed / total_blocks, "分块计算语义覆盖度")
        profile_path = runtime.finish()
        if profile_path:
            relative = f"results/legacy-models/{job_id}/ort-profile.json"
            result["staged"][profile_path.relative_to(root).as_posix()] = relative
            result["files"].append(relative)
        uint8 = all(source.dtypes[i - 1] == "uint8" for i in indexes)
        quality = ["agricultural_accuracy_unverified", *runtime.qc]
        if not uint8:
            quality.append("radiometric_scaling_unverified")
        if grid["training_gsd_cm"] is None:
            quality.append("training_gsd_unknown")
        public["semantic_sampling"] = grid | {
            "tile_size": inference.size,
            "overlap_pixels": inference.overlap,
            "seam": "linear_logit_blend",
            "rgb_scaling": "identity_uint8" if uint8 else "window_p2_p98",
            "qc": quality,
        }
        algorithm_run = {
            "id": "legacy:" + job_id,
            "job_id": job_id,
            "observation_id": params["observation_id"],
            "created_at": now(),
            "version": VERSION,
            "algorithms": ["semantic_coverage"],
            "params": public,
            "input_snapshot": params["_input"] | {"sha256": digest},
            "plot_revision": collection["revision"],
            "plot_snapshot": collection,
            "model": runtime.model,
            "definitions": {
                "coverage": "100 × class pixels / valid classified source pixels",
                "area": "foreground class pixels × affine pixel area in m²",
            },
        }
        result["measurements"] = _measurements(
            params, public, runtime.model, digest, source, geometries, counts, expected, flags
        )
        result["summary"] = {
            "scope": "raster" if whole else "plots",
            "plot_count": 0 if whole else len(polygons),
            "class_count": inference.channels,
            "measurement_count": len(result["measurements"]),
            "model_id": runtime.model["id"],
            "model_version": runtime.model["version"],
            "model_sha256": runtime.model["sha256"],
            "raster_dataset_id": params["dataset_id"],
            "plot_revision": collection["revision"],
            "sampling": public["semantic_sampling"],
        }
        if target is not None:
            levels = []
            longest = max(source.width, source.height)
            while longest > BLOCK_SIZE:
                levels.append(2 ** (len(levels) + 1))
                longest = ceil(longest / 2)
            if levels:
                progress(0.94, "生成类别栅格概览")
                target.build_overviews(levels, Resampling.nearest)
            stack.close()
            dataset = _dataset(class_path, source, params, algorithm_run, colors, levels)
            result["datasets"].append(dataset)
            result["staged"][class_path.relative_to(root).as_posix()] = dataset["path_rel"]
    if signature(path) != params["_input"]["file_signature"]:
        raise UserError("输入影像在计算期间发生变化", "input_changed", 409)
    return write_evidence(root, staging, job_id, algorithm_run, result, progress)
