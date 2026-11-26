"""Read a consistent project snapshot and derive samples from RGB raster windows."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from pyproj import CRS, Geod, Transformer
from rasterio.enums import ColorInterp, Resampling
from rasterio.errors import RasterioError, WindowError
from rasterio.features import geometry_window
from rasterio.windows import Window
from shapely import STRtree
from shapely.geometry import Polygon, box, mapping, shape
from shapely.ops import transform

from ..core import UserError, inside, sqlite_readonly_uri
from ..legacy_models.catalog import ALGORITHMS as LEGACY_ALGORITHMS
from ..phenotyping import signature
from ..services.presentation import raster_role
from . import dataset
from .schemas import ProjectDatasetSource, ProjectObservationChoice, ProjectSourceCatalog
from .source_records import Sample, check_cancel, collect

GEOD = Geod(ellps="WGS84")
RGB = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)


def _read(path: Path) -> tuple[Path, dict, dict, dict]:
    if not path.is_absolute():
        raise UserError("请选择项目的绝对目录", "cv_relative_path")
    root = dataset._source_root(path)
    database = dataset._source_file(root, root / "yzpt.db")
    try:
        with closing(sqlite3.connect(sqlite_readonly_uri(database), uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            entities = {}
            for row in db.execute(
                "SELECT id, kind, parent_id, name, data FROM entity WHERE deleted_at IS NULL "
                "AND kind IN ('project','experiment','observation','dataset','field','algorithm_run') "
                "ORDER BY kind, name, id",
            ):
                entities[row["id"]] = dict(row) | {"data": json.loads(row["data"])}
            project = next((row for row in entities.values() if row["kind"] == "project"), None)
            if not project or project["data"].get("home") or project["data"].get("modelops"):
                raise UserError("所选目录不是育种表型项目", "not_workspace", 404)
            plots = defaultdict(list)
            for row in db.execute("SELECT * FROM plot ORDER BY plot_code, id"):
                plots[row["observation_id"]].append(dict(row) | {
                    "geom": json.loads(row["geom"]), "data": json.loads(row["data"]),
                })
    except (sqlite3.DatabaseError, ValueError) as error:
        raise UserError("项目数据库无法读取", "workspace_unreadable", 409) from error
    return root, project, entities, plots


def _rasters(entities: dict, observation_id: str) -> list[dict]:
    return [row for row in entities.values()
            if row["kind"] == "dataset" and row["parent_id"] == observation_id
            and row["data"].get("kind") == "raster"
            and (raster_role(row["data"]) == "rgb"
                 or (not raster_role(row["data"]) and row["data"].get("meta", {}).get("count", 0) >= 3))]


def _runs(entities: dict, observation_id: str, raster_id: str) -> list[dict]:
    return [row for row in entities.values() if row["kind"] == "algorithm_run"
            and row["parent_id"] == observation_id
            and any(key == "panicle_count" or LEGACY_ALGORITHMS.get(key, {}).get("output_kind") == "detection"
                    for key in row["data"].get("algorithms", []))
            and row["data"].get("input_snapshot", {}).get("dataset_id") == raster_id]


def _attribute(row: dict, attribute: str | None) -> str | None:
    value = row["data"].get(attribute) if attribute else None
    if not isinstance(value, (str, int, float, bool)) or value == "":
        return None
    return str(value).strip() or None


def catalog(path: Path) -> ProjectSourceCatalog:
    root, project, entities, plots = _read(path)
    observations = []
    for row in entities.values():
        if row["kind"] != "observation":
            continue
        rasters = []
        for raster in _rasters(entities, row["id"]):
            runs = []
            for run in _runs(entities, row["id"], raster["id"]):
                if _detection_path(root, run).is_file():
                    runs.append({"id": run["id"], "name": run["data"].get("created_at") or run["id"]})
            rasters.append({"id": raster["id"], "name": raster["name"], "detection_runs": runs})
        fields = {key for plot in plots[row["id"]] for key in plot["data"]
                  if not key.startswith("_") and _attribute(plot, key) is not None}
        observations.append(ProjectObservationChoice(
            id=row["id"], name=row["name"], date=row["data"].get("observed_at"),
            experiment=entities[row["parent_id"]]["name"], plot_count=len(plots[row["id"]]),
            attributes=sorted(fields), rasters=rasters,
        ))
    return ProjectSourceCatalog(id=project["id"], name=project["name"], observations=observations)


def _detection_path(root: Path, run: dict) -> Path:
    job_id = run["data"]["job_id"]
    if run["id"].startswith("legacy:"):
        return inside(root, f"results/legacy-models/{job_id}/detections.geojson")
    return inside(root, f"results/phenotyping/{job_id}/panicle-detections.geojson")


def _pixel_gsd_m(source, window: Window, to_lonlat: Transformer) -> tuple[float, float]:
    x, y = window.col_off + window.width / 2, window.row_off + window.height / 2
    a, b, c = [to_lonlat.transform(*(source.transform * point))
               for point in ((x, y), (x + 1, y), (x, y + 1))]
    return GEOD.inv(*a, *b)[2], GEOD.inv(*a, *c)[2]


def _project_geometry(row: dict, crs, buffer_m: float):
    geom = shape(row["geom"])
    geom = transform(Transformer.from_crs(row["crs"], crs, always_xy=True).transform, geom)
    if not buffer_m:
        return geom
    centre = geom.centroid
    lon, lat = Transformer.from_crs(crs, 4326, always_xy=True).transform(centre.x, centre.y)
    metric = CRS.from_proj4(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m")
    prepared = transform(Transformer.from_crs(crs, metric, always_xy=True).transform, geom).buffer(buffer_m)
    return transform(Transformer.from_crs(metric, crs, always_xy=True).transform, prepared)


def _window_polygon(source, window: Window) -> Polygon:
    x, y = window.col_off, window.row_off
    return Polygon([source.transform * xy for xy in (
        (x, y), (x + window.width, y), (x + window.width, y + window.height), (x, y + window.height),
    )])


def _offsets(length: int, size: int, stride: int) -> list[int]:
    last = max(0, length - size)
    offsets = list(range(0, last + 1, stride))
    return offsets if offsets[-1] == last else [*offsets, last]


def _windows(
    source, plots: list[dict], request: ProjectDatasetSource, cancel=None,
) -> Iterator[tuple[Window, dict | None]]:
    geometries = []
    for plot in plots:
        check_cancel(cancel)
        geom = _project_geometry(plot, source.crs, request.buffer_m)
        try:
            window = geometry_window(source, [mapping(geom)])
        except WindowError:
            continue
        if request.mode == "plot_crop":
            yield window, plot
        else:
            geometries.append(geom)
    if request.mode == "plot_crop" or (request.tile_extent == "plots" and not geometries):
        return
    tree = STRtree(geometries)
    size, stride = request.tile_size, request.tile_size - request.overlap
    # Keep all chips aligned to the raster-wide pixel grid, including the far edges.
    for y in _offsets(source.height, size, stride):
        for x in _offsets(source.width, size, stride):
            check_cancel(cancel)
            window = Window(x, y, size, size)
            if request.tile_extent == "raster" or len(tree.query(_window_polygon(source, window), predicate="intersects")):
                yield window, None


def _inputs(path: Path, request: ProjectDatasetSource, task_type: str) -> tuple:
    root, project, entities, observation_plots = _read(path)
    observation = entities.get(request.observation_id)
    if not observation or observation["kind"] != "observation":
        raise UserError("所选观测不存在", "cv_observation_missing", 404)
    raster = next((row for row in _rasters(entities, observation["id"])
                   if row["id"] == request.raster_id), None)
    if raster is None:
        raise UserError("请选择该观测的 RGB 正射影像", "cv_raster_mismatch")
    plots = observation_plots[observation["id"]]
    if (request.mode == "plot_crop" or request.tile_extent == "plots") and not plots:
        raise UserError("该观测没有已保存的小区", "cv_plots_missing")
    if request.class_attribute and task_type != "image_classification":
        raise UserError("小区类别属性只用于图像分类", "cv_format_task_mismatch")
    run = None
    if request.detection_run_id:
        if task_type != "object_detection":
            raise UserError("已保存的检测框只用于目标检测", "cv_format_task_mismatch")
        run = next((row for row in _runs(entities, observation["id"], raster["id"])
                    if row["id"] == request.detection_run_id), None)
        if not run or not _detection_path(root, run).is_file():
            raise UserError("没有找到该影像的已保存检测结果", "cv_detections_missing", 404)
    source = inside(root, raster["data"]["path_rel"])
    if not source.is_file():
        raise UserError("RGB 影像文件不存在", "cv_source_missing", 404)
    return root, project, entities, observation, plots, raster, source, run


def _bands(source, raster: dict) -> list[int]:
    mapping = {band["role"]: band["index"] for band in raster["data"].get("meta", {}).get("bands", [])
               if "role" in band and "index" in band}
    if all(role in mapping for role in ("red", "green", "blue")):
        bands = [mapping[role] for role in ("red", "green", "blue")]
    else:
        bands = [source.colorinterp.index(color) + 1 for color in RGB if color in source.colorinterp]
    if not bands and raster_role(raster["data"]) == "rgb":
        bands = [1, 2, 3]
    if (not source.crs or len(set(bands)) != 3
            or any(index < 1 or index > source.count for index in bands)):
        raise UserError("影像缺少有效坐标系或 RGB 波段", "cv_rgb_required")
    return bands


def inspect(path: Path, request: ProjectDatasetSource, task_type: str) -> dict:
    _root, _project, _entities, _observation, plots, raster, source_path, run = _inputs(path, request, task_type)
    classes = sorted({label for plot in plots if (label := _attribute(plot, request.class_attribute)) is not None})
    if request.class_attribute and not classes:
        raise UserError("所选小区属性没有可用类别值", "cv_class_attribute_missing")
    try:
        with rasterio.open(source_path) as source:
            _bands(source, raster)
            if request.mode == "plot_crop":
                count = sum(1 for _ in _windows(source, plots, request))
            elif request.tile_extent == "raster":
                stride = request.tile_size - request.overlap
                count = len(_offsets(source.width, request.tile_size, stride)) * len(
                    _offsets(source.height, request.tile_size, stride))
            else:
                count = None
    except RasterioError as error:
        raise UserError("无法打开 RGB 影像", "cv_invalid_raster") from error
    warnings = []
    if run:
        warnings.append("保存的检测结果将标为模型预测、未审核")
    elif not classes:
        warnings.append("未选择项目标签，样本将作为待标注图像导入")
    if count is None:
        warnings.append(f"该观测有 {len(plots)} 个已保存小区")
    return {
        "path": str(path), "task_type": task_type, "detected_format": request.mode,
        "compatible": count is None or count > 0, "image_count": count,
        "annotation_file_count": int(run is not None), "classes": classes,
        "suggested_group_count": (count or 0) if request.mode == "plot_crop" else 1,
        "warnings": warnings,
    }


def _hash(path: Path, cancel) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            check_cancel(cancel)
            digest.update(chunk)
    return digest.hexdigest()


def _model_labels(path: Path, run: dict, raster_sha: str, crs, provenance: dict) -> list[tuple]:
    if run["data"]["input_snapshot"].get("sha256") != raster_sha:
        raise UserError("检测结果对应的影像内容已变更", "cv_detection_source_changed", 409)
    content = path.read_bytes()
    document = json.loads(content)
    projection = Transformer.from_crs(document["crs"], crs, always_xy=True)
    provenance["detection"] = {"run_id": run["id"], "job_id": run["data"]["job_id"],
                               "sha256": hashlib.sha256(content).hexdigest(), "model": document.get("model")}
    result = []
    for feature in document["features"]:
        properties = feature["properties"]
        name = properties.get("class_name") or properties.get("class")
        if not isinstance(name, str) or not name:
            raise UserError("保存的检测结果缺少类别名称", "cv_invalid_label")
        result.append((transform(projection.transform, shape(feature["geometry"])), properties | {"class": name}))
    return result


def _objects(source, window: Window, width: int, height: int, labels: list[tuple],
             tree: STRtree, names: list[str], plot: dict | None) -> list[dict]:
    inverse = ~source.window_transform(window)
    pixel_extent = box(0, 0, window.width, window.height)
    result = []
    for index in tree.query(_window_polygon(source, window), predicate="intersects"):
        geom, properties = labels[index]
        if plot is not None and properties.get("plot_id") != plot["id"]:
            continue
        pixel = transform(lambda x, y: (inverse.a * x + inverse.b * y + inverse.c,
                                        inverse.d * x + inverse.e * y + inverse.f), geom)
        clipped = pixel.intersection(pixel_extent)
        if clipped.is_empty or clipped.area <= 0:
            continue
        x0, y0, x1, y1 = clipped.bounds
        bbox = [x0 * width / window.width, y0 * height / window.height,
                (x1 - x0) * width / window.width, (y1 - y0) * height / window.height]
        result.append(dataset._object(names.index(properties["class"]), bbox, None, len(result) + 1)
                      | {"source": "model", "review": "unreviewed",
                         "confidence": properties.get("confidence"), "model_id": properties.get("model_id")})
    return result


def _samples(
    source, raster: dict, plots: list[dict], request: ProjectDatasetSource, provenance: dict,
    labels: list[tuple], names: list[str], working: Path, progress, cancel,
) -> Iterator[Sample]:
    bands = _bands(source, raster)
    tree = STRtree([geom for geom, _ in labels])
    temporary = working / "sample.png"
    to_lonlat = Transformer.from_crs(source.crs, 4326, always_xy=True)
    for index, (window, plot) in enumerate(_windows(source, plots, request, cancel), start=1):
        check_cancel(cancel)
        gx, gy = _pixel_gsd_m(source, window, to_lonlat)
        if not all(math.isfinite(gsd) and gsd > 0 for gsd in (gx, gy)):
            raise UserError("无法计算影像地面分辨率", "cv_invalid_gsd")
        width, height = int(window.width), int(window.height)
        if target := request.target_gsd_m:
            estimated_width, estimated_height = width * gx / target, height * gy / target
            if max(estimated_width, estimated_height) > 32_000_000:
                raise UserError("单张裁剪图像过大，请提高目标 GSD 或减小缓冲", "cv_image_too_large")
            width, height = max(1, round(estimated_width)), max(1, round(estimated_height))
        if width * height > 32_000_000:
            raise UserError("单张裁剪图像过大，请提高目标 GSD 或减小缓冲", "cv_image_too_large")
        image = source.read(bands, window=window, out_shape=(3, height, width), masked=True,
                            boundless=request.mode == "orthomosaic_tiles", resampling=Resampling.bilinear)
        if np.ma.getmaskarray(image).all():
            continue
        rgb = image.filled(0).transpose(1, 2, 0)
        if rgb.dtype != np.uint8:
            values = np.asarray(image.compressed())
            values = values[np.isfinite(values)]
            if not values.size:
                continue
            low, high = np.percentile(values, [2, 98])
            rgb = np.nan_to_num(np.clip((rgb - low) * (255 / max(high - low, 1e-8)), 0, 255)).astype(np.uint8)
        Image.fromarray(rgb).save(temporary)
        x, y = int(window.col_off), int(window.row_off)
        groups = {
            "flight": provenance["observation_id"], "date": provenance["observation_date"],
            "experiment": provenance["experiment_id"], "gsd": math.sqrt(
                gx * window.width / width * gy * window.height / height),
        }
        if plot:
            groups.update(plot=plot["plot_code"], field=plot["field_id"], group=plot["plot_code"])
        else:
            groups["group"] = provenance["raster_id"]
        label = _attribute(plot, request.class_attribute) if plot else None
        objects = _objects(source, window, width, height, labels, tree, names, plot) if labels else []
        yield Sample(
            temporary, f"{plot['plot_code']}.png" if plot else f"tile-{x}-{y}.png", groups,
            objects=objects, label=names.index(label) if label is not None else None,
            metadata={"window": [x, y, int(window.width), int(window.height)],
                      "plot_id": plot["id"] if plot else None, "gsd_xy_m": [
                          gx * window.width / width, gy * window.height / height]},
            labelled=bool(label is not None or objects),
        )
        if index == 1 or index % 10 == 0:
            progress(min(0.9, 0.12 + 0.78 * index / (len(plots) if plot else index + 100)), f"读取影像窗口 {index}")


def import_project(
    workshop: Path, path: Path, request: ProjectDatasetSource, *, task_type: str,
    working: Path, progress, cancel,
) -> tuple[dict, dict]:
    root, project, entities, observation, plots, raster, raster_path, run = _inputs(path, request, task_type)
    before = signature(raster_path)
    progress(0.03, "校验项目影像")
    raster_sha = _hash(raster_path, cancel)
    provenance = {
        "kind": "project", "project_path": str(root), "project_id": project["id"],
        "observation_id": observation["id"], "observation_date": observation["data"].get("observed_at"),
        "experiment_id": observation["parent_id"], "experiment": entities[observation["parent_id"]]["name"],
        "raster_id": raster["id"], "raster_file": raster["data"]["path_rel"], "raster_sha256": raster_sha,
        "plot_revision": observation["data"].get("plot_revision", 0),
        "plots_sha256": hashlib.sha256(dataset.canonical({"plots": plots})).hexdigest(),
        "parameters": request.model_dump(),
    }
    try:
        with rasterio.open(raster_path) as source:
            _bands(source, raster)
            provenance["grid"] = {"crs": source.crs.to_string(), "transform": list(source.transform)[:6],
                                  "width": source.width, "height": source.height}
            labels = _model_labels(_detection_path(root, run), run, raster_sha, source.crs, provenance) if run else []
            names = sorted({properties["class"] for _, properties in labels}
                           | {label for plot in plots
                              if (label := _attribute(plot, request.class_attribute)) is not None})
            if request.class_attribute and not names:
                raise UserError("所选小区属性没有可用类别值", "cv_class_attribute_missing")
            samples = _samples(source, raster, plots, request, provenance, labels, names, working, progress, cancel)
            result = collect(workshop, samples, task_type=task_type, names=names,
                             data_format=request.mode, provenance=provenance, cancel=cancel,
                             source="model" if run else "import")
    except (RasterioError, OSError, ValueError, KeyError) as error:
        raise UserError("无法读取项目影像或检测结果", "cv_project_source_invalid") from error
    if signature(raster_path) != before:
        raise UserError("项目影像在导入期间发生变化", "cv_source_changed", 409)
    return result
