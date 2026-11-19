import rasterio
from rasterio.io import DatasetReader

from ..core import UserError, inside
from ..db import Workspace
from ..phenotyping.height import UNIT_FACTORS, band_unit
from ..phenotyping.schemas import MeasurementRequest
from ..plot_dependencies import content_version, geometry_version
from ..schemas import ElevationMetadata


def save_elevation(ws: Workspace, identifier: str, body: ElevationMetadata) -> dict:
    with ws.lock:
        dataset = ws.get("dataset", identifier)
        data = dataset["data"]
        if data.get("kind") != "raster" or data.get("role") == "derived":
            raise UserError("请选择单波段源高程影像", "invalid_elevation")
        try:
            with rasterio.open(inside(ws.require(), data["path_rel"])) as src:
                if src.count != 1:
                    raise UserError("高程影像必须为单波段", "invalid_elevation")
        except rasterio.errors.RasterioIOError as error:
            raise UserError("无法读取所选高程影像", "input_unreadable") from error
        meta = data.get("meta", {}) | body.model_dump(exclude={"expected_revision"})
        meta["vertical_datum"] = body.vertical_datum.strip()
        meta["bands"] = [
            {
                "index": 1,
                "name": body.data_role.upper(),
                "role": body.data_role,
                "unit": body.vertical_unit,
            }
        ]
        return ws.update("dataset", identifier, {"meta": meta}, revision=body.expected_revision)


def elevation_unit(source: DatasetReader, meta: dict, role: str) -> str:
    if meta.get("data_role") != role or source.count != 1 or not source.crs:
        raise UserError(f"请选择已登记为 {role.upper()} 的单波段地理栅格", "invalid_elevation")
    unit = meta.get("vertical_unit") or band_unit(source)
    if unit not in UNIT_FACTORS:
        raise UserError(f"请在高程资料中确认 {role.upper()} 的垂直单位", "unknown_vertical_unit")
    return unit


def prepare_height(ws: Workspace, body: MeasurementRequest, dataset: dict, observation: dict,
                   source: DatasetReader, layout: dict) -> dict:
    from .phenotyping import current_source

    meta = dataset["data"].get("meta", {})
    context = {
        "method": body.ground_method,
        "dsm_unit": elevation_unit(source, meta, "dsm"),
        "dsm_datum": (meta.get("vertical_datum") or "").strip(),
    }
    if body.ground_method == "fit":
        if body.dtm_dataset_id:
            raise UserError("已选择裸土 DTM，请使用 DTM 差值方法", "ground_method_conflict")
        crs = layout["crs"]
        versions = {str(f["id"]): geometry_version(f["geometry"], crs) for f in layout["features"]}
        return context | {
            "layout_version": content_version(versions),
            "layout": {"crs": crs, "geometries": [f["geometry"] for f in layout["features"]]},
        }
    if not body.dtm_dataset_id:
        raise UserError("请选择同试验的裸土 DTM", "dtm_required")
    dtm = ws.get("dataset", body.dtm_dataset_id)
    if (
        dtm["id"] == dataset["id"]
        or dtm["data"].get("kind") != "raster"
        or (ws.get("observation", dtm["parent_id"])["parent_id"] != observation["parent_id"])
    ):
        raise UserError("裸土 DTM 须属于同一试验且与 DSM 不同", "invalid_dtm")
    dtm_meta = dtm["data"].get("meta", {})
    path = inside(ws.require(), dtm["data"]["path_rel"])
    if not path.is_file():
        raise UserError("裸土 DTM 文件不存在", "input_missing")
    with rasterio.open(path) as reference:
        unit = elevation_unit(reference, dtm_meta, "dtm")
    datum = (dtm_meta.get("vertical_datum") or "").strip()
    if (
        not datum
        or datum.casefold() in {"unknown", "未知", "未确认"}
        or datum != context["dsm_datum"]
    ):
        raise UserError("DSM 与裸土 DTM 须登记相同且已确认的垂直基准", "vertical_datum_mismatch")
    return context | {
        "dtm": {
            "id": dtm["id"],
            "name": dtm["name"],
            "unit": unit,
            "datum": datum,
            "path_rel": dtm["data"]["path_rel"],
            "dependency": current_source(ws, dtm),
        }
    }


def height_dependency_flags(ws: Workspace, row: dict, layout_version: str | None,
                            datasets: dict, sources: dict) -> list[str]:
    from .phenotyping import current_source

    if row.get("ground_layout_version") and row["ground_layout_version"] != layout_version:
        return ["stale_geometry"]
    identifier = row.get("ground_dataset_id")
    if not identifier:
        return []
    if identifier not in datasets:
        return ["source_deleted"]
    if identifier not in sources:
        sources[identifier] = current_source(ws, datasets[identifier])
    return ["source_changed"] if sources[identifier] != row["ground_dependency"] else []
