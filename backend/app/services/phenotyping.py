from __future__ import annotations

from typing import TYPE_CHECKING

import rasterio
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import UserError, inside, now, uid
from ..db import Entity, Workspace, json_text
from ..phenotyping import signature
from ..phenotyping.catalog import ALGORITHMS, VERSION, catalog
from ..phenotyping.identity import latest_complete_jobs, measurement_identity
from ..phenotyping.schemas import MeasurementRequest, RecipeReplayRequest, RecipeView
from ..plot_dependencies import content_version, geometry_issue, geometry_version
from ..plots import Plots
from .elevation import height_dependency_flags, prepare_height

if TYPE_CHECKING:
    from ..jobs import Jobs

__all__ = ["catalog", "submit_measurement", "list_measurements", "list_recipes", "save_recipe",
           "replay_recipe", "publish_measurements"]


def observation_geometry(workspace: Workspace, observation_id: str) -> tuple[int, dict]:
    collection = Plots(workspace).collection(observation_id)
    versions = {str(feature["id"]): geometry_version(feature["geometry"], collection["crs"])
                for feature in collection["features"]}
    return collection["revision"], versions


def current_source(workspace: Workspace, dataset: dict) -> dict:
    data = dataset["data"]
    path = inside(workspace.require(), data["path_rel"]) if data.get("path_rel") else None
    meta = data.get("meta", {})
    return {"file": signature(path) if path and path.is_file() else None,
            "semantics": content_version({key: meta.get(key) for key in (
                "bands", "data_role", "crs", "vertical_unit", "vertical_datum",
            )})}


def prepare_measurement(
    workspace: Workspace, plots: Plots, body: MeasurementRequest, *, whole_raster: bool = False,
) -> dict:
    observation = workspace.get("observation", body.observation_id)
    dataset = workspace.get("dataset", body.dataset_id)
    if dataset["parent_id"] != observation["id"] or dataset["data"].get("kind") != "raster":
        raise UserError("须选择当前观测的栅格影像", "invalid_input")
    meta = dataset["data"].get("meta", {})
    if meta.get("data_role") in {"dsm", "plot_mask", "dtm"} and any(
        key not in {"zonal_stats", "band_math", "plant_height"} for key in body.algorithms
    ):
        raise UserError("高程或掩膜数据不能作为植被指数波段", "invalid_spectral_input")
    collection = ({"type": "FeatureCollection", "features": [], "crs": None,
                   "revision": plots.revision(observation["id"])}
                  if whole_raster else plots.collection(observation["id"]))
    layout = collection
    expected_plot_count = len(collection["features"])
    if body.plot_ids:
        collection = layout | {"features": [feature for feature in layout["features"]
                                            if str(feature["id"]) in body.plot_ids]}
        if len(collection["features"]) != len(body.plot_ids):
            raise UserError("所选小区不属于当前观测或已删除", "invalid_plot_selection")
    if not whole_raster and not collection["features"]:
        raise UserError("当前观测没有已保存的小区", "plots_required")
    path = inside(workspace.require(), dataset["data"]["path_rel"])
    if not path.is_file():
        raise UserError("输入影像文件不存在", "input_missing")
    band_map = {band["role"]: band["index"] for band in meta.get("bands", [])
                if band.get("role") in {"red", "green", "blue", "nir", "rededge"}}
    confirmed_roles = {band["index"]: band["role"] for band in meta.get("bands", [])
                       if band.get("role") in {"red", "green", "blue", "nir", "rededge"}}
    for role, index in body.band_map.items():
        if index in confirmed_roles and confirmed_roles[index] != role:
            raise UserError("波段映射与影像已确认的光谱角色冲突", "band_role_conflict")
    band_map.update(body.band_map)
    required = {role for key in body.algorithms for role in ALGORITHMS[key]["required_bands"]}
    if required - band_map.keys():
        missing = "、".join(sorted(required - band_map.keys()))
        raise UserError("影像缺少已确认的波段角色：" + missing, "missing_bands")
    selected = {role: band_map[role] for role in required}
    if len(set(selected.values())) != len(selected):
        raise UserError("不同光谱角色不能使用同一波段", "ambiguous_band_roles")
    expression_bands = []
    with rasterio.open(path) as source:
        height = prepare_height(workspace, body, dataset, observation, source, layout) if (
            "plant_height" in body.algorithms) else None
        if not source.crs:
            raise UserError("输入影像缺少坐标系", "missing_georeference")
        if any(index < 1 or index > source.count for index in selected.values()) or (
            "zonal_stats" in body.algorithms and body.zonal_band > source.count
        ):
            raise UserError("波段序号超出影像范围", "invalid_band")
        if "band_math" in body.algorithms:
            from ..phenotyping.expression import validate_expression

            expression_bands = validate_expression(body.expression, source.count)
            bands = {band["index"]: band for band in meta.get("bands", [])}
            band_semantics = {
                str(index): {
                    "role": bands.get(index, {}).get("role"),
                    "unit": bands.get(index, {}).get("unit"),
                    "scale": source.scales[index - 1],
                    "offset": source.offsets[index - 1],
                }
                for index in expression_bands
            }
    prepared = body.model_dump() | {"band_map": selected, "_plots": collection,
        "_expected_plot_count": expected_plot_count,
        "_source_dependency": current_source(workspace, dataset),
        "_observation": observation,
        "_input": {"dataset_id": dataset["id"], "dataset_revision": dataset["updated_at"],
                   "path_rel": dataset["data"]["path_rel"], "file_signature": signature(path)}}
    if expression_bands:
        prepared["_expression_bands"] = expression_bands
        prepared["_band_semantics"] = band_semantics
    if height:
        prepared["_height"] = height
    if "panicle_count" in body.algorithms:
        from ..model_library import resolve, task_compatible

        model = resolve(body.detection_model_id)
        if not task_compatible(model.task, "panicle_detection"):
            raise UserError("须选择穗数检测模型", "model_task_mismatch")
        prepared["_model"] = model.model_dump(exclude={"path", "scope", "available"})
    return prepared


def submit_measurement(
    workspace: Workspace, jobs: Jobs, plots: Plots, body: MeasurementRequest, *,
    operation_key: str | None = None, owner_run_id: str | None = None,
    request_hash: str | None = None, observation_revision: str | None = None,
    dataset_revision: str | None = None, plot_revision: int | None = None,
) -> dict:
    """Classic and Agent use the same revision-bound, durable Job submission."""
    with workspace.lock:
        observation = workspace.get("observation", body.observation_id)
        if observation_revision is not None and observation["updated_at"] != observation_revision:
            raise UserError("观测版本已改变", "revision_conflict", 409)
        if dataset_revision is not None and workspace.get("dataset", body.dataset_id)[
            "updated_at"
        ] != dataset_revision:
            raise UserError("输入影像版本已改变", "revision_conflict", 409)
        if plot_revision is not None and plots.revision(body.observation_id) != plot_revision:
            raise UserError("小区版本已改变", "revision_conflict", 409)
        params = prepare_measurement(workspace, plots, body)
        if request_hash:
            params["_agent_request_hash"] = request_hash
        return jobs.submit("phenotyping", body.name or "表型解析", params,
                           operation_key=operation_key, owner_run_id=owner_run_id)


def publish_measurements(
    workspace: Workspace, session: Session, job_id: str, job_data: dict, payload: dict,
) -> None:
    """Called within the Job publisher's transaction after promoting immutable files."""
    algorithm_run = payload["algorithm_run"] | {"owner_run_id": job_data.get("owner_run_id")}
    records = [("algorithm_run", algorithm_run["id"], algorithm_run)]
    records.extend(("trait_measurement", item["id"], item) for item in payload["measurements"])
    identifiers = list(dict.fromkeys(identifier for _, identifier, _ in records))
    existing_records = {}
    # Bound host parameters for SQLite builds with a conservative variable limit.
    for offset in range(0, len(identifiers), 500):
        existing_records.update((row.id, row) for row in session.scalars(
            select(Entity).where(Entity.id.in_(identifiers[offset:offset + 500])),
        ))
    for kind, identifier, data in records:
        existing = existing_records.get(identifier)
        if existing:
            if existing.kind != kind or existing.data.get("job_id") != job_id:
                raise UserError("测量记录编号冲突", "measurement_conflict", 409)
            continue
        row = Entity(id=identifier, kind=kind, parent_id=data["observation_id"],
                     name=data.get("trait_label", "表型解析"), data=data,
                     created_at=now(), updated_at=now())
        session.add(row)
        existing_records[identifier] = row
    workspace.audit(session, "phenotyping.published", algorithm_run["id"],
                    {"job_id": job_id, "measurement_count": len(payload["measurements"])})
    payload["measurement_ids"] = [item["id"] for item in payload["measurements"]]
    payload["algorithm_run_id"] = algorithm_run["id"]


def list_measurements(workspace: Workspace, observation_id: str | None = None,
                      experiment_id: str | None = None, latest: bool = True,
                      job_id: str | None = None) -> list[dict]:
    with workspace.lock:
        if observation_id:
            workspace.get("observation", observation_id)
        if experiment_id:
            workspace.get("experiment", experiment_id)
        observations = {item["id"]: item for item in workspace.list("observation")}
        datasets = {item["id"]: item for item in workspace.list("dataset")}
        if job_id:
            job = workspace.get("job", job_id)["data"]
            if job["state"] != "succeeded":
                raise UserError("该作业尚未发布测量记录", "measurement_missing", 404)
            with workspace.session() as session:
                stored = session.scalars(select(Entity).where(
                    Entity.kind == "trait_measurement",
                    json_text(Entity.data, "job_id") == job_id,
                ).order_by(Entity.created_at, Entity.id))
                rows = [workspace.serialize(row) for row in stored]
        else:
            rows = workspace.list("trait_measurement", observation_id)
        output = []
        geometries: dict[str, tuple[int, dict]] = {}
        layouts = {}
        sources: dict[str, dict] = {}
        for row in rows:
            data = row["data"]
            observation = observations.get(data["observation_id"])
            if observation_id and data["observation_id"] != observation_id:
                continue
            if job_id and data["job_id"] != job_id:
                continue
            if (not job_id and observation is None) or (
                experiment_id and data["experiment_id"] != experiment_id
            ):
                continue
            flags = list(data["qc"])
            if observation and data.get("geometry_version") and observation["id"] not in geometries:
                geometries[observation["id"]] = observation_geometry(workspace, observation["id"])
            revision, versions = geometries.get(data["observation_id"], (
                (observation or {}).get("data", {}).get("plot_revision", 0), {},
            ))
            if not observation or (data.get("sampling_scope") != "raster"
                and geometry_issue(data, revision, versions.get(data.get("plot_id")))):
                flags.append("stale_geometry")
            if data["dataset_id"] not in datasets:
                flags.append("source_deleted")
            elif data.get("source_dependency"):
                dataset_id = data["dataset_id"]
                if dataset_id not in sources:
                    sources[dataset_id] = current_source(workspace, datasets[dataset_id])
                if sources[dataset_id] != data["source_dependency"]:
                    flags.append("source_changed")
            if data["trait"] == "plant_height":
                oid = data["observation_id"]
                if data.get("ground_layout_version") and oid not in layouts:
                    layouts[oid] = content_version(versions)
                flags = list(dict.fromkeys(flags + height_dependency_flags(
                    workspace, data, layouts.get(oid), datasets, sources)))
            output.append(data | measurement_identity(data)
                          | {"qc": flags, "created_at": row["created_at"]})
        return latest_complete_jobs(output, "analysis_key") if latest and not job_id else output


def list_recipes(workspace: Workspace) -> list[dict]:
    return [row["data"] for row in workspace.list("phenotype_recipe")]


def save_recipe(workspace: Workspace, job_id: str, name: str) -> dict:
    with workspace.lock:
        name = name.strip()
        if not name:
            raise UserError("方法名称不能为空", "invalid_name")
        existing = next((item for item in list_recipes(workspace)
                         if item["source_job_id"] == job_id and item["name"] == name), None)
        if existing:
            return existing
        job = workspace.get("job", job_id)["data"]
        if job["type"] != "phenotyping" or job["state"] != "succeeded":
            raise UserError("须选择成功完成的表型解析任务", "recipe_source_invalid")
        result = job["result"]
        if not any(item["value"] is not None for item in result["measurements"]):
            raise UserError("任务没有有效测量值，不能保存方法", "recipe_no_valid_measurements")
        files = list(result.get("files", []))
        files.extend(dataset["path_rel"] for dataset in result.get("datasets", []))
        if not files or any(not inside(workspace.require(), item).is_file() for item in files):
            raise UserError("方法来源产物缺失", "recipe_artifact_missing")
        params = {key: value for key, value in result["algorithm_run"]["params"].items()
                  if key not in {"observation_id", "dataset_id", "dtm_dataset_id", "plot_ids", "name", "band_map"}}
        recipe = RecipeView(id=uid(), name=name, version=VERSION, source_job_id=job_id,
            source_algorithm_run_id=result["algorithm_run_id"], created_at=now(), params=params,
            required_bands=sorted({role for algorithm in params["algorithms"]
                                   for role in ALGORITHMS[algorithm]["required_bands"]}),
            validation="computed_with_valid_measurements", files=files,
            model_ref=result["algorithm_run"].get("model")).model_dump()
        workspace.add("phenotype_recipe", recipe, identifier=recipe["id"])
        return recipe


def recipe_parameters(workspace: Workspace, recipe_id: str) -> dict:
    recipe = workspace.get("phenotype_recipe", recipe_id)["data"]
    if recipe["version"] != VERSION:
        raise UserError("方法算法版本不可用", "recipe_version_unavailable")
    if any(not inside(workspace.require(), path).is_file() for path in recipe["files"]):
        raise UserError("方法来源产物缺失", "recipe_artifact_missing")
    if recipe.get("model_ref"):
        from ..model_library import resolve

        current_model = resolve(recipe["model_ref"]["id"])
        if current_model.sha256 != recipe["model_ref"]["sha256"]:
            raise UserError("方法引用的穗数模型版本已改变", "recipe_model_changed", 409)
    return recipe["params"]


def replay_recipe(workspace: Workspace, jobs: Jobs, plots: Plots, recipe_id: str,
                  body: RecipeReplayRequest, **options) -> dict:
    with workspace.lock:
        request = MeasurementRequest.model_validate(recipe_parameters(workspace, recipe_id) | body.model_dump())
        return submit_measurement(workspace, jobs, plots, request, **options)
