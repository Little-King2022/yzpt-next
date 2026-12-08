from __future__ import annotations

import math
import warnings
from contextlib import ExitStack
from pathlib import Path
from typing import Callable

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.errors import NotGeoreferencedWarning
from rasterio.shutil import copy as raster_copy
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import calculate_default_transform, transform_geom
from rasterio.windows import Window, from_bounds
from rasterio.windows import transform as window_transform
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from ..core import UserError


def declared_band_units(source) -> tuple[str | None, ...]:
    """Read band units without GDAL's fallback to a GeoTIFF vertical CRS axis unit."""
    if source.driver != "GTiff" or not any(source.units):
        return source.units
    # GTiffRasterBand::GetUnitType falls through to the projection whenever the
    # band has no UnitType. An independent header-only open retains UnitType
    # metadata but intentionally suppresses georeferencing for this query.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with rasterio.open(source.name, GEOREF_SOURCES="NONE") as header:
            return header.units


def native_grid(source, crs):
    return calculate_default_transform(source.crs, crs, source.width, source.height, *source.bounds)


def guard_resolution(requested: float, native: float) -> None:
    if not math.isfinite(requested) or requested < native / 4:
        raise UserError("目标分辨率过细", "resolution_too_fine")


def guard_size(width: int, height: int) -> None:
    if width * height > 2**32:
        raise UserError("输出影像过大", "output_too_large")


def write_cog(source: str | Path, output: str | Path) -> None:
    raster_copy(
        str(source),
        str(output),
        driver="COG",
        compress="DEFLATE",
        blocksize=256,
        overview_resampling="NEAREST",
        BIGTIFF="IF_SAFER",
        NUM_THREADS="2",
    )


def write_blocks(source, output: Path, progress: Callable, *, indexes=None, mask=None) -> None:
    from rasterio.features import geometry_mask

    indexes = indexes or list(range(1, source.count + 1))
    profile = source.profile.copy()
    profile.update(
        driver="GTiff",
        count=len(indexes),
        tiled=True,
        blockxsize=512,
        blockysize=512,
        compress="deflate",
        BIGTIFF="IF_SAFER",
    )
    with rasterio.open(output, "w", **profile) as dst:
        for band, index in enumerate(indexes, 1):
            dst.set_band_description(band, source.descriptions[index - 1] or f"Band {index}")
        total = max(1, ((dst.width + 511) // 512) * ((dst.height + 511) // 512))
        for i, (_, window) in enumerate(dst.block_windows(1)):
            data = source.read(indexes, window=window, masked=True)
            if mask is not None:
                outside = geometry_mask(mask, data.shape[1:], dst.window_transform(window))
                data.mask = np.ma.getmaskarray(data) | outside
            dst.write(data.filled(dst.nodata if dst.nodata is not None else 0), window=window)
            progress((i + 1) / total, "处理影像")


def clip_view(src, geometries: list[dict], crs: str, stack: ExitStack):
    geometries = [transform_geom(crs, src.crs, geom) for geom in geometries]
    bounds = unary_union([shape(geom) for geom in geometries]).bounds
    window = from_bounds(*bounds, src.transform)
    left, top = max(0, math.floor(window.col_off)), max(0, math.floor(window.row_off))
    right = min(src.width, math.ceil(window.col_off + window.width))
    bottom = min(src.height, math.ceil(window.row_off + window.height))
    if right <= left or bottom <= top:
        raise UserError("裁剪范围与影像没有重叠", "empty_clip")
    window = Window(left, top, right - left, bottom - top)
    view = stack.enter_context(
        WarpedVRT(
            src,
            crs=src.crs,
            transform=window_transform(window, src.transform),
            width=int(window.width),
            height=int(window.height),
            nodata=src.nodata or 0,
        )
    )
    return view, geometries


def raster_tool(paths: list[Path], output: Path, params: dict, progress: Callable) -> None:
    tool = params["tool"]
    with ExitStack() as stack:
        sources = [stack.enter_context(rasterio.open(path)) for path in paths]
        first = sources[0]
        if any(src.crs is None for src in sources):
            raise UserError("影像没有地理参考", "missing_georeference")
        resampling = Resampling[params.get("resampling", "nearest")]
        if tool in ("mosaic", "stack"):
            if tool == "mosaic" and any(src.count != first.count for src in sources):
                raise UserError("拼接影像的波段数不一致", "band_count_mismatch")
            views = [
                stack.enter_context(WarpedVRT(src, crs=first.crs, resampling=resampling))
                for src in sources
            ]
            if tool == "stack":
                transform, width, height = first.transform, first.width, first.height
            else:
                resolutions = [abs(src.res[0]) for src in views]
                mode = params.get("resolution_mode", "first")
                resolution = (
                    min(resolutions)
                    if mode == "highest"
                    else max(resolutions)
                    if mode == "lowest"
                    else params["resolution"]
                    if mode == "custom"
                    else resolutions[0]
                )
                guard_resolution(resolution, min(min(src.res) for src in views))
                left = min(src.bounds.left for src in views)
                top = max(src.bounds.top for src in views)
                right = max(src.bounds.right for src in views)
                bottom = min(src.bounds.bottom for src in views)
                transform = from_origin(left, top, resolution, resolution)
                width, height = (
                    math.ceil((right - left) / resolution),
                    math.ceil((top - bottom) / resolution),
                )
            guard_size(width, height)
            aligned = [
                stack.enter_context(
                    WarpedVRT(
                        src,
                        crs=first.crs,
                        transform=transform,
                        width=width,
                        height=height,
                        nodata=src.nodata if src.nodata is not None else 0,
                        resampling=resampling,
                    )
                )
                for src in sources
            ]
            indexes = [
                item.get("bands") or list(range(1, src.count + 1))
                for src, item in zip(sources, params["inputs"], strict=True)
            ]
            profile = first.profile | dict(
                driver="GTiff",
                transform=transform,
                width=width,
                height=height,
                tiled=True,
                blockxsize=512,
                blockysize=512,
                compress="deflate",
                BIGTIFF="IF_SAFER",
                nodata=first.nodata or 0,
                count=sum(map(len, indexes)) if tool == "stack" else first.count,
            )
            with rasterio.open(output, "w", **profile) as dst:
                descriptions = (
                    [
                        src.descriptions[index - 1] or f"Band {index}"
                        for src, bands in zip(sources, indexes, strict=True)
                        for index in bands
                    ]
                    if tool == "stack"
                    else first.descriptions
                )
                for band, description in enumerate(descriptions, 1):
                    dst.set_band_description(band, description)
                total = math.ceil(width / 512) * math.ceil(height / 512)
                for i, (_, window) in enumerate(dst.block_windows(1)):
                    arrays = [
                        src.read(bands if tool == "stack" else None, window=window, masked=True)
                        for src, bands in zip(aligned, indexes, strict=True)
                    ]
                    if tool == "stack":
                        data = np.ma.concatenate(arrays)
                    else:
                        data = arrays[0]
                        for other in arrays[1:]:
                            method = params.get("overlap", "first")
                            if method == "min":
                                data = np.ma.where(
                                    data.mask,
                                    other,
                                    np.ma.where(other.mask, data, np.minimum(data, other)),
                                )
                            elif method == "max":
                                data = np.ma.where(
                                    data.mask,
                                    other,
                                    np.ma.where(other.mask, data, np.maximum(data, other)),
                                )
                            else:
                                data = (
                                    np.ma.where(other.mask, data, other)
                                    if method == "last"
                                    else np.ma.where(data.mask, other, data)
                                )
                    dst.write(data.filled(dst.nodata), window=window)
                    progress((i + 1) / total, "处理影像")
            return
        src = first
        mask = None
        if tool in ("reproject", "resample", "standardize"):
            crs = params.get("crs", src.crs)
            transform, width, height = native_grid(src, crs)
            requested = params.get("resolution")
            if requested is not None:
                guard_resolution(requested, min(abs(transform.a), abs(transform.e)))
                transform, width, height = calculate_default_transform(
                    src.crs,
                    crs,
                    src.width,
                    src.height,
                    *src.bounds,
                    resolution=requested,
                )
            guard_size(width, height)
            dtype = params.get("dtype", src.dtypes[0])
            nodata = params.get("nodata", src.nodata)
            src = stack.enter_context(
                WarpedVRT(
                    src,
                    crs=crs,
                    transform=transform,
                    width=width,
                    height=height,
                    dtype=dtype,
                    nodata=nodata,
                    resampling=resampling,
                )
            )
        elif tool == "clip":
            if params.get("bbox"):
                from shapely.geometry import box

                geometries = [mapping(box(*params["bbox"]))]
                crs = params["bbox_crs"]
            elif params.get("mask_path"):
                import pyogrio

                frame = pyogrio.read_dataframe(params["mask_path"])
                if frame.crs is None:
                    raise UserError("掩膜没有坐标系", "missing_crs")
                geometries, crs = [mapping(geom) for geom in frame.geometry], str(frame.crs)
            else:
                collection = params["_plots"]
                geometries = [
                    feature["geometry"]
                    for feature in collection["features"]
                    if (params.get("plot_ids") is None or feature["id"] in params["plot_ids"])
                    and (
                        not params.get("field_id")
                        or feature["properties"]["field_id"] == params["field_id"]
                    )
                ]
                crs = collection["crs"]
            if not geometries:
                raise UserError("没有可裁剪的掩膜", "empty_mask")
            src, geometries = clip_view(src, geometries, crs, stack)
            if params.get("mask_outside", True):
                mask = geometries
        guard_size(src.width, src.height)
        write_blocks(src, output, progress, indexes=params["inputs"][0].get("bands"), mask=mask)


def convert(source: Path, destination: Path, format: str, progress: Callable) -> None:
    if format == "COG":
        write_cog(source, destination)
        return
    driver = {"GeoTIFF": "GTiff", "ERDAS IMG": "HFA", "ENVI": "ENVI", "PNG": "PNG", "JPEG": "JPEG"}[
        format
    ]
    if format not in ("PNG", "JPEG"):
        raster_copy(str(source), str(destination), driver=driver)
        return
    with rasterio.open(source) as src:
        count = 1 if src.count < 3 else 3 if format == "JPEG" else 4 if src.count == 4 else 3
        indexes = list(range(1, count + 1))
        raw = destination.with_suffix(".raw.tif")
        sample = src.read(
            indexes, out_shape=(count, min(512, src.height), min(512, src.width)), masked=True
        )
        limits = [(float(b.min()), float(b.max())) for b in sample]
        with rasterio.open(
            raw,
            "w",
            driver="GTiff",
            width=src.width,
            height=src.height,
            count=count,
            dtype="uint8",
            crs=src.crs,
            transform=src.transform,
            tiled=True,
            blockxsize=512,
            blockysize=512,
        ) as dst:
            for _, window in dst.block_windows(1):
                data = src.read(indexes, window=window, masked=True)
                if src.dtypes[0] != "uint8":
                    data = np.ma.stack(
                        [
                            np.clip(
                                (b.astype("float64") - low) * 255 / max(high - low, 1e-9), 0, 255
                            )
                            for b, (low, high) in zip(data, limits, strict=True)
                        ]
                    )
                dst.write(data.filled(0).astype("uint8"), window=window)
                progress(min(0.99, (window.row_off + window.height) / src.height), "转换影像")
        raster_copy(str(raw), str(destination), driver=driver, WORLDFILE="YES")
        raw.unlink()
