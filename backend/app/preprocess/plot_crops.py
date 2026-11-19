from __future__ import annotations

import json
import math
from contextlib import ExitStack
from pathlib import Path
from typing import Callable

import numpy as np
import rasterio
from loguru import logger
from PIL import Image
from pyproj import CRS, Transformer
from rasterio.enums import Resampling
from shapely.geometry import mapping, shape
from shapely.ops import transform

from ..core import UserError, inside, uid
from . import provenance
from .kernel import clip_view, write_blocks

SHEET_SIZE = 256
SHEET_LIMIT = 16
SHEET_BACKGROUND = 24


def directory_size(directory: Path) -> int:
    # Missing directories and files that vanish while measuring count as zero.
    total = 0
    try:
        entries = list(directory.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.is_file():
                total += entry.stat().st_size
        except OSError:
            continue
    return total


def contact_sheet(paths: list[Path], output: Path) -> None:
    columns = math.ceil(math.sqrt(len(paths)))
    rows = math.ceil(len(paths) / columns)
    cell = SHEET_SIZE // columns
    samples = []
    for path in paths:
        with rasterio.open(path) as src:
            scale = min(cell / src.width, cell / src.height)
            width, height = max(1, round(src.width * scale)), max(1, round(src.height * scale))
            samples.append(
                src.read(
                    out_shape=(src.count, height, width), masked=True, resampling=Resampling.nearest
                )
            )
    # One stretch for the whole sheet keeps the crops comparable.
    channels = [0, 1, 2] if samples[0].shape[0] >= 3 else [0, 0, 0]
    limits = []
    for channel in channels:
        valid = np.concatenate([sample[channel].compressed() for sample in samples])
        valid = valid[np.isfinite(valid)]
        limits.append(
            (float(np.percentile(valid, 2)), float(np.percentile(valid, 98)))
            if valid.size
            else (0, 1)
        )
    sheet = np.full((rows * cell, columns * cell, 3), SHEET_BACKGROUND, dtype=np.uint8)
    for i, sample in enumerate(samples):
        top = (i // columns) * cell + (cell - sample.shape[1]) // 2
        left = (i % columns) * cell + (cell - sample.shape[2]) // 2
        for target, (channel, (low, high)) in enumerate(zip(channels, limits, strict=True)):
            band = sample[channel].astype("float64")
            scaled = np.clip((band.filled(low) - low) / max(high - low, 1e-9) * 255, 0, 255).astype(
                np.uint8
            )
            scaled[np.ma.getmaskarray(band)] = SHEET_BACKGROUND
            sheet[top : top + band.shape[0], left : left + band.shape[1], target] = scaled
    Image.fromarray(sheet).save(output)


def split(root: Path, params: dict, progress: Callable) -> dict:
    source = params["inputs"][0]
    observation = params.get("target_observation_id") or params["observation_id"]
    relative = f"plots/{observation}/{source['dataset_id']}"
    directory = inside(root, f"cache/{params['_job_id']}/crops")
    directory.mkdir(parents=True, exist_ok=True)
    collection = params["_plots"]
    features = [
        feature
        for feature in collection["features"]
        if params.get("plot_ids") is None or feature["id"] in params["plot_ids"]
    ]
    if not features:
        raise UserError("当前观测没有已保存的小区", "no_saved_plots")
    items, statuses = [], []
    with rasterio.open(inside(root, source["path_rel"])) as src:
        for i, feature in enumerate(features):
            code = feature["properties"]["plot_code"]
            # Validate even database-derived codes before constructing any path.
            destination = inside(directory, code + ".tif")
            try:
                geom = shape(feature["geometry"])
                crs = CRS(collection["crs"])
                if params.get("buffer_m"):
                    centre = transform(
                        Transformer.from_crs(crs, 4326, always_xy=True).transform, geom.centroid
                    )
                    metric = CRS.from_proj4(
                        f"+proj=aeqd +lat_0={centre.y} +lon_0={centre.x} +datum=WGS84 +units=m"
                    )
                    geom = transform(
                        Transformer.from_crs(crs, metric, always_xy=True).transform, geom
                    )
                    geom = geom.buffer(params["buffer_m"])
                    crs = metric
                if geom.is_empty:
                    raise UserError("缓冲后小区为空", "empty_plot")
                with ExitStack() as stack:
                    view, geometries = clip_view(src, [mapping(geom)], crs.to_string(), stack)
                    write_blocks(
                        view,
                        destination,
                        lambda value, message: progress(
                            (i + value) / len(features), f"第 {i + 1}/{len(features)} 项 · {code}"
                        ),
                        mask=geometries if params.get("mask_outside", True) else None,
                    )
                    items.append(
                        {
                            "plot_id": feature["id"],
                            "plot_code": code,
                            "path_rel": f"{relative}/{code}.tif",
                            "width": view.width,
                            "height": view.height,
                            "bounds": list(view.bounds),
                        }
                    )
                statuses.append({"state": "succeeded", "plot_id": feature["id"], "plot_code": code})
            except Exception as error:
                logger.exception("Plot crop failed")
                destination.unlink(missing_ok=True)
                statuses.append(
                    {
                        "state": "failed",
                        "plot_id": feature["id"],
                        "plot_code": code,
                        "message": error.title
                        if isinstance(error, UserError)
                        else "小区影像生成失败",
                    }
                )
    if not items:
        return {"items": statuses, "datasets": [], "all_failed": True}
    (directory / "index.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    identifier = uid()
    staged = {directory.relative_to(root).as_posix(): relative}
    dataset = {
        "id": identifier,
        "name": source["name"],
        "kind": "plot_crop",
        "role": "plot_crop",
        "observation_id": observation,
        "path_rel": relative,
        "format": "GeoTIFF",
        "crs": src.crs.to_string(),
        "size_bytes": directory_size(directory),
        "meta": {
            "count": len(items),
            "items": items,
            "source_dataset_id": source["dataset_id"],
            "provenance": provenance(params, [source]),
        },
    }
    try:
        # Evenly spaced picks keep large collections representative.
        shown = (
            items
            if len(items) <= SHEET_LIMIT
            else [items[i * len(items) // SHEET_LIMIT] for i in range(SHEET_LIMIT)]
        )
        thumbnail = inside(root, f"cache/{params['_job_id']}/{identifier}.png")
        contact_sheet([directory / (item["plot_code"] + ".tif") for item in shown], thumbnail)
        dataset["thumbnail_rel"] = f"thumbnails/{identifier}.png"
        staged[thumbnail.relative_to(root).as_posix()] = dataset["thumbnail_rel"]
    except Exception:
        # The preview is cosmetic; the crops themselves are already complete.
        logger.exception("Plot crop thumbnail failed")
    progress(1, "小区分割完成")
    return {"items": statuses, "datasets": [dataset], "staged": staged}


def backfill_sizes(workspace, records: list[dict]) -> list[dict]:
    root = workspace.require()
    result = []
    for record in records:
        data = record["data"]
        if data.get("kind") == "plot_crop" and not data.get("size_bytes"):
            try:
                size = directory_size(inside(root, data["path_rel"]))
            except UserError:
                size = 0
            if size:
                meta = data.get("meta", {})
                record = workspace.update(
                    "dataset",
                    record["id"],
                    {
                        "size_bytes": size,
                        "meta": meta | {"count": meta.get("count") or len(meta.get("items", []))},
                    },
                )
        result.append(record)
    return result


def plot_crops(workspace, observation_id: str, source_dataset_id: str | None = None) -> list[dict]:
    workspace.get("observation", observation_id)
    return [
        record["data"]
        for record in workspace.list("dataset", observation_id)
        if record["data"].get("kind") == "plot_crop"
        and (
            source_dataset_id is None
            or record["data"]["meta"]["source_dataset_id"] == source_dataset_id
        )
    ]
