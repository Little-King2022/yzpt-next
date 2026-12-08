"""Affine GCP correction and exact reference-grid registration with GDAL/Rasterio."""

from __future__ import annotations

import math
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

import numpy as np
import rasterio
from affine import Affine
from pyproj import CRS
from rasterio.enums import ColorInterp, MaskFlags, Resampling
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from shapely.geometry import MultiPoint, Polygon

from ..core import UserError
from .kernel import declared_band_units, guard_resolution, guard_size


def _linear(transform: Affine) -> np.ndarray:
    return np.array([[transform.a, transform.b], [transform.d, transform.e]])


def _pixels(dataset, xy: np.ndarray, label: str) -> np.ndarray:
    transform = dataset.transform
    try:
        pixels = np.linalg.solve(_linear(transform), (xy - [transform.c, transform.f]).T).T
    except np.linalg.LinAlgError as exc:
        raise UserError(f"{label}影像的地理变换不可逆", "invalid_geotransform") from exc
    # A point on an outer edge is a valid corner GCP.
    if np.any(pixels < -1e-6) or np.any(pixels > [dataset.width + 1e-6, dataset.height + 1e-6]):
        raise UserError(f"控制点超出{label}影像范围", "control_point_outside")
    return pixels


def _fit_affine(pixels: np.ndarray, targets: np.ndarray) -> tuple[Affine, np.ndarray]:
    # Fit centered differences. Projected coordinates can have large false eastings.
    center, target_center = pixels.mean(axis=0), targets.mean(axis=0)
    design = pixels - center
    coeff, _, rank, singular = np.linalg.lstsq(design, targets - target_center, rcond=None)
    if rank != 2 or singular[-1] <= singular[0] * 1e-8 or np.linalg.cond(coeff) >= 1e8:
        raise UserError("控制点共线或过于集中，无法可靠拟合仿射变换", "degenerate_control_points")
    offset = target_center - center @ coeff
    transform = Affine(coeff[0, 0], coeff[1, 0], offset[0], coeff[0, 1], coeff[1, 1], offset[1])
    return transform, design @ coeff - (targets - target_center)


def _footprint(transform: Affine, width: int, height: int) -> Polygon:
    return Polygon(
        [transform @ (x, y) for x, y in ((0, 0), (width, 0), (width, height), (0, height))]
    )


def _dimension(distance: float, resolution: float) -> int:
    length = distance / resolution
    # Do not turn 10.00000000001 pixels of numerical noise into an empty eleventh column.
    return max(1, math.ceil(length - min(1e-7, 1e-11 * length)))


def _grid(source, reference, fit: Affine, resolution: float | None) -> tuple[Affine, int, int]:
    footprint = _footprint(fit, source.width, source.height)
    if reference is not None:
        bounds = _footprint(reference.transform, reference.width, reference.height)
        if footprint.intersection(bounds).area <= 0:
            raise UserError("配准后影像与参考影像没有重叠区域", "empty_registration")
        return reference.transform, reference.width, reference.height
    native = math.sqrt(abs(fit.determinant))
    step = native if resolution is None else float(resolution)
    guard_resolution(step, native)
    left, bottom, right, top = footprint.bounds
    return (
        from_origin(left, top, step, step),
        _dimension(right - left, step),
        _dimension(top - bottom, step),
    )


def _band_metadata(source, dst, indexes: list[int]) -> None:
    if quantity := source.tags().get("YZPT_QUANTITY"):
        # A geometric warp only changes sampling locations; downstream calibration checks
        # need the physical quantity even when this GeoTIFF is used outside the project.
        dst.update_tags(YZPT_QUANTITY=quantity)
    dst.scales = tuple(source.scales[i - 1] for i in indexes)
    dst.offsets = tuple(source.offsets[i - 1] for i in indexes)
    dst.colorinterp = tuple(source.colorinterp[i - 1] for i in indexes)
    units = declared_band_units(source)
    for band, index in enumerate(indexes, 1):
        dst.set_band_description(band, source.descriptions[index - 1])
        if unit := units[index - 1]:
            dst.set_band_unit(band, unit)
        # Resampling changes pixel statistics. Wavelength and other band descriptors still apply.
        tags = {k: v for k, v in source.tags(index).items() if not k.startswith("STATISTICS_")}
        if tags:
            dst.update_tags(band, **tags)
        if source.colorinterp[index - 1] == ColorInterp.palette:
            dst.write_colormap(band, source.colormap(index))


def _warp(
    source,
    output: Path,
    indexes: list[int],
    fit: Affine,
    crs,
    grid: Affine,
    width: int,
    height: int,
    resampling: str,
    progress: Callable,
) -> None:
    nodata = source.nodata
    has_alpha = ColorInterp.alpha in source.colorinterp
    has_mask = any(MaskFlags.per_dataset in flags for flags in source.mask_flag_enums)
    use_mask = has_mask or has_alpha or nodata is None
    options = dict(
        src_crs=crs,
        src_transform=fit,
        crs=crs,
        transform=grid,
        width=width,
        height=height,
        resampling=Resampling[resampling],
        warp_mem_limit=64,
        UNIFIED_SRC_NODATA="NO",
    )
    if use_mask:
        # The VRT alpha channel distinguishes real zeros from newly uncovered pixels.
        options.update(add_alpha=not has_alpha, src_nodata=None)
    profile = dict(
        driver="GTiff",
        width=width,
        height=height,
        crs=crs,
        transform=grid,
        dtype=source.dtypes[indexes[0] - 1],
        count=len(indexes),
        nodata=nodata,
        tiled=True,
        blockxsize=256,
        blockysize=256,
        compress="deflate",
        BIGTIFF="IF_SAFER",
    )
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), WarpedVRT(source, **options) as view:
        alpha = view.colorinterp.index(ColorInterp.alpha) + 1 if use_mask else None
        with rasterio.open(output, "w", **profile) as dst:
            _band_metadata(source, dst, indexes)
            total = math.ceil(width / 256) * math.ceil(height / 256)
            for index, (_, window) in enumerate(dst.block_windows(1), 1):
                for band, src_index in enumerate(indexes, 1):
                    dst.write(view.read(src_index, window=window), band, window=window)
                if alpha is not None:
                    dst.write_mask(view.read(alpha, window=window) > 0, window=window)
                progress(index / total, "重采样校正影像")


def spatial_correction(paths: list[Path], output: Path, params: dict, progress: Callable) -> dict:
    """Fit measured source-world / destination-world pairs and warp the original pixels once."""
    registration = params["tool"] == "registration"
    if len(paths) != (2 if registration else 1):
        raise UserError("请选择源影像和所需的参考影像", "invalid_input")
    if registration and paths[0].resolve() == paths[1].resolve():
        raise UserError("源影像和参考影像相同", "invalid_reference")
    if any(path.resolve() == output.resolve() for path in paths):
        raise UserError("校正结果不能覆盖输入影像", "invalid_output")
    points = params["points"]
    ids = [p["id"] for p in points]
    if len(points) < 3 or len(set(ids)) != len(points):
        raise UserError("仿射校正需要至少三个编号唯一的控制点", "invalid_control_points")
    src_xy = np.array([[p["src_x"], p["src_y"]] for p in points], dtype="float64")
    dst_xy = np.array([[p["dst_x"], p["dst_y"]] for p in points], dtype="float64")
    for xy in (src_xy, dst_xy):
        if not np.isfinite(xy).all() or len(np.unique(xy, axis=0)) != len(points):
            raise UserError("控制点坐标重复或无效", "invalid_control_points")
    with ExitStack() as stack:
        source = stack.enter_context(rasterio.open(paths[0]))
        reference = stack.enter_context(rasterio.open(paths[1])) if registration else None
        if not source.crs or (reference is not None and not reference.crs):
            raise UserError("影像缺少地理坐标系", "missing_georeference")
        if ColorInterp.palette in source.colorinterp and params.get(
            "resampling", "nearest"
        ) not in {"nearest", "mode"}:
            raise UserError("类别影像请使用最近邻或众数重采样", "categorical_resampling")
        crs = reference.crs if registration else rasterio.crs.CRS.from_user_input(params["crs"])
        target_system = CRS.from_user_input(crs)
        if not (target_system.is_projected or target_system.is_geographic):
            raise UserError("目标坐标系须包含平面或经纬度坐标", "invalid_target_crs")
        src_pixels = _pixels(source, src_xy, "源")
        fit, errors = _fit_affine(src_pixels, dst_xy)
        grid, width, height = _grid(source, reference, fit, params.get("resolution"))
        if registration:
            _pixels(reference, dst_xy, "参考")
        guard_size(width, height)
        indexes = params["inputs"][0].get("bands") or list(source.indexes)
        if not set(indexes).issubset(source.indexes):
            raise UserError("源影像波段序号超出范围", "invalid_bands")
        progress(0, "控制点拟合完成")
        with TemporaryDirectory(dir=output.parent) as folder:
            staging = Path(folder) / "warped.tif"
            _warp(
                source,
                staging,
                indexes,
                fit,
                crs,
                grid,
                width,
                height,
                params.get("resampling", "nearest"),
                progress,
            )
            staging.replace(output)
        distances = np.linalg.norm(errors, axis=1)
        pixels = np.linalg.norm(np.linalg.solve(_linear(grid), errors.T).T, axis=1)
        return {
            "method": "affine",
            "source_crs": str(source.crs),
            "target_crs": str(crs),
            "residual_unit": target_system.axis_info[0].unit_name,
            "point_count": len(points),
            "degrees_of_freedom": 2 * len(points) - 6,
            "control_hull_fraction": MultiPoint(src_pixels).convex_hull.area
            / (source.width * source.height),
            "rmse": float(np.sqrt(np.mean(distances**2))),
            "rmse_pixels": float(np.sqrt(np.mean(pixels**2))),
            "max_error_pixels": float(pixels.max()),
            "residuals": [
                {
                    "id": key,
                    "dx": float(dx),
                    "dy": float(dy),
                    "error": float(distance),
                    "pixels": float(pixel),
                }
                for key, (dx, dy), distance, pixel in zip(
                    ids, errors, distances, pixels, strict=True
                )
            ],
            "pixel_to_target_gdal": list(fit.to_gdal()),
            "grid": {"transform_gdal": list(grid.to_gdal()), "width": width, "height": height},
            "resampling": params.get("resampling", "nearest"),
        }
