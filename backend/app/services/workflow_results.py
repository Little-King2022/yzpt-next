from __future__ import annotations

from collections import Counter, defaultdict

import rasterio
from rasterio.warp import transform_geom
from shapely.geometry import Polygon, shape
from sqlalchemy import select

from ..analysis.statistics import EXCLUDED_QC
from ..core import UserError, inside, now
from ..db import Entity, Workspace
from ..phenotyping.schemas import MeasurementRequest, RecipeReplayRequest
from ..plot_dependencies import content_version
from ..workflow_models import (
    BatchRequest,
    ReadinessItem,
    ResultSetJob,
    ResultSetObservation,
    ResultSetRequest,
    ResultSetSummary,
    ReviewRequest,
)
from .phenotyping import list_measurements, prepare_measurement, recipe_parameters
from .trial_design import save_version, stable_id, version_view

HARD_QC = {
    "outside_raster", "no_valid_pixels", "empty_pixel_footprint", "source_deleted",
    "source_changed", "stale_geometry",
}


def reviews(workspace: Workspace, purpose: str) -> dict:
    records = sorted(workspace.list("quality_review"), key=lambda row: (
        row["created_at"], row["id"],
    ))
    return {row["parent_id"]: version_view(row) for row in records if row["data"]["purpose"] == purpose}


def disposition(row: dict, review: dict | None, *, historical: bool = False) -> dict:
    flags = set(row.get("qc", []))
    hard = flags & (HARD_QC - {"stale_geometry", "source_changed", "source_deleted"}
                    if historical else HARD_QC)
    decision = review["data"]["decision"] if review else None
    has_value = row.get("value") is not None
    reasons = sorted(hard)
    if not has_value:
        reasons.append("missing_value")
    if decision in {"excluded", "needs_review"}:
        reasons.append(decision)
    if decision != "included":
        reasons.extend(sorted((flags & EXCLUDED_QC) - hard))
    return {"analysis_included": not reasons, "exclusion_reasons": reasons, "quality_review": review}


def save_review(workspace: Workspace, measurement_id: str, body: ReviewRequest, actor: str) -> dict:
    with workspace.lock:
        measurement = workspace.get("trait_measurement", measurement_id)["data"]
        row = next(value for value in list_measurements(workspace, job_id=measurement["job_id"])
                   if value["id"] == measurement_id)
        if body.decision == "included" and (
            row.get("value") is None or HARD_QC.intersection(row["qc"])
        ):
            raise UserError("该测量缺少有效值或来源已变化", "hard_quality_error")
        reason = body.reason.strip()
        if not reason:
            raise UserError("须填写复核理由", "review_reason_required")
        return save_version(workspace, "quality_review", measurement_id, body.model_dump() | {
            "reason": reason, "measurement_id": measurement_id, "job_id": measurement["job_id"],
            "actor": actor, "policy": "measurement-qc-v1", "reviewed_at": now(),
        })


def batch_preflight(workspace: Workspace, plots, request: BatchRequest) -> tuple[list, dict]:
    workspace.get("experiment", request.experiment_id)
    identifiers = [item.observation_id for item in request.items]
    if len(set(identifiers)) != len(identifiers):
        raise UserError("同一批次内的观测不能重复", "duplicate_observation")
    readiness, prepared = [], {}
    recipe = recipe_parameters(workspace, request.recipe_id) if request.recipe_id else None
    for item in request.items:
        base = {"observation_id": item.observation_id, "dataset_id": item.dataset_id}
        try:
            observation = workspace.get("observation", item.observation_id)
            if observation["parent_id"] != request.experiment_id:
                raise UserError("观测不属于批次的试验", "mixed_experiments")
            if recipe is not None:
                binding = item.model_dump(include=set(RecipeReplayRequest.model_fields))
                item = MeasurementRequest.model_validate(recipe | binding)
            params = prepare_measurement(workspace, plots, item)
            if request.recipe_id:
                params["_recipe_id"] = request.recipe_id
            geometry = params["_plots"]
            source_path = inside(workspace.require(), params["_input"]["path_rel"])
            with rasterio.open(source_path) as source:
                footprint = Polygon([source.transform * corner for corner in (
                    (0, 0), (source.width, 0), (source.width, source.height), (0, source.height),
                )])
                if ground := params.get("_height", {}).get("dtm"):
                    with rasterio.open(inside(workspace.require(), ground["path_rel"])) as dtm:
                        corners = [(0, 0), (dtm.width, 0), (dtm.width, dtm.height), (0, dtm.height)]
                        bounds = Polygon([dtm.transform * corner for corner in corners])
                        footprint = footprint.intersection(shape(transform_geom(
                            dtm.crs, source.crs, bounds.__geo_interface__)))
                available = sum(footprint.intersection(shape(transform_geom(
                    geometry["crs"], source.crs, feature["geometry"],
                ))).area > 0 for feature in geometry["features"])
            expected = len(geometry["features"])
            if not available:
                readiness.append(ReadinessItem(**base, state="blocked", code="outside_raster",
                    reason="所选小区没有影像覆盖", expected=expected))
                continue
            token = content_version(params)
            prepared[item.observation_id] = params
            partial = available < expected
            readiness.append(ReadinessItem(**base, state="review_required" if partial else "ready",
                expected=expected, available=available, plot_revision=geometry["revision"],
                band_map=params["band_map"], token=token, code="partial_coverage" if partial else None,
                reason="部分小区没有影像覆盖" if partial else None))
        except UserError as error:
            readiness.append(ReadinessItem(**base, state="blocked", code=error.code, reason=error.title))
        except (OSError, rasterio.errors.RasterioError):
            readiness.append(ReadinessItem(**base, state="blocked", code="input_unreadable",
                                           reason="无法读取影像或转换小区坐标"))
    return readiness, prepared


def read_batch(workspace: Workspace, identifier: str) -> dict:
    row = version_view(workspace.get("measurement_batch", identifier))
    jobs = {entry["data"]["operation_key"]: entry["data"] for entry in workspace.list("job")
            if entry["data"].get("operation_key", "").startswith(f"batch:{identifier}:")}
    items = []
    for item in row["data"]["items"]:
        job = jobs.get(f"batch:{identifier}:{item['observation_id']}")
        if not job:
            summary = {"state": "blocked" if item["state"] == "blocked" else "pending"}
        else:
            result = job.get("result") or {}
            summary = {"state": job["state"], "job_id": job["id"], "message": job["message"],
                       "published": result.get("measurement_count", 0),
                       "output_ids": result.get("measurement_ids", [])[:20]}
        items.append(item | summary)
    states = Counter(item["state"] for item in items)
    return row | {"data": {key: value for key, value in row["data"].items()
                            if key not in {"prepared", "request_hash"}}
                  | {"kind": "measurement_batch", "items": items, "states": dict(states),
                     "published_measurements": sum(item.get("published", 0) for item in items)}}


def submit_batch(workspace: Workspace, jobs, plots, request: BatchRequest, *, key: str,
                 owner_run_id: str | None = None, retry_of: str | None = None) -> dict:
    with workspace.lock:
        identifier = stable_id("batch", workspace.binding()["workspace_id"], key)
        digest = content_version(request.model_dump() | {"retry_of": retry_of})
        try:
            record = workspace.get("measurement_batch", identifier)
        except UserError as error:
            if error.status != 404:
                raise
            readiness, prepared = batch_preflight(workspace, plots, request)
            for item in readiness:
                expected = request.tokens.get(item.observation_id)
                if request.tokens and expected != item.token:
                    raise UserError("输入在预检后已变化，请重新预检", "revision_conflict", 409)
            record = workspace.add("measurement_batch", {
                "experiment_id": request.experiment_id, "request": request.model_dump(),
                "items": [item.model_dump() for item in readiness], "prepared": prepared,
                "request_hash": digest, "owner_run_id": owner_run_id, "retry_of": retry_of,
            }, request.experiment_id, identifier)
        if record["data"]["request_hash"] != digest:
            raise UserError("操作编号已用于不同批次", "operation_conflict", 409)
        return resume_batch(workspace, jobs, identifier)


def resume_batch(workspace: Workspace, jobs, identifier: str) -> dict:
    with workspace.lock:
        record = workspace.get("measurement_batch", identifier)
        owner = record["data"]["owner_run_id"]
        current = read_batch(workspace, identifier)
        for item in current["data"]["items"]:
            if item["state"] == "pending":
                observation_id = item["observation_id"]
                params = record["data"]["prepared"][observation_id]
                jobs.submit("phenotyping", params["name"] or "表型解析", params,
                            operation_key=f"batch:{identifier}:{observation_id}", owner_run_id=owner)
        return read_batch(workspace, identifier)


def retry_batch(workspace: Workspace, jobs, plots, identifier: str, *, key: str,
                owner_run_id: str | None = None) -> dict:
    with workspace.lock:
        previous = read_batch(workspace, identifier)["data"]
        retryable = {row["observation_id"] for row in previous["items"]
                     if row["state"] in {"failed", "canceled", "cancelled", "blocked", "interrupted"}}
        request = BatchRequest.model_validate(previous["request"])
        if not retryable:
            raise UserError("批次没有可重试的项目", "batch_retry_empty")
        body = request.model_copy(update={
            "items": [item for item in request.items if item.observation_id in retryable], "tokens": {},
        })
        return submit_batch(workspace, jobs, plots, body, key=key, owner_run_id=owner_run_id,
                            retry_of=identifier)


def create_result_set(workspace: Workspace, request: ResultSetRequest) -> dict:
    with workspace.lock:
        workspace.get("experiment", request.experiment_id)
        chosen = {}
        collisions = []
        for job_id in dict.fromkeys(request.job_ids):
            rows = list_measurements(workspace, job_id=job_id)
            if not rows or any(row["experiment_id"] != request.experiment_id for row in rows):
                raise UserError("所选作业没有该试验的已发布测量", "invalid_result_job")
            for row in rows:
                key = (row["observation_id"], row["plot_id"], row["analysis_key"])
                if previous := chosen.get(key):
                    collisions.append({"used": previous["id"], "omitted": row["id"]})
                else:
                    chosen[key] = row
        if collisions and request.conflict == "reject":
            raise UserError("多个作业包含相同小区和指标，请明确选择作业优先顺序", "result_set_conflict", 409)
        rows = list(chosen.values())
        return save_version(workspace, "phenotype_result_set", request.experiment_id, {
            **request.model_dump(), "measurement_ids": [row["id"] for row in rows],
            "observation_ids": sorted({row["observation_id"] for row in rows}),
            "conflicts": collisions, "coverage": dict(Counter(row["observation_id"] for row in rows)),
        })


def result_set_summary(workspace: Workspace, identifier: str) -> ResultSetSummary:
    """Describe a saved result set without returning its per-measurement identifiers."""
    with workspace.lock:
        record = workspace.get("phenotype_result_set", identifier)
        data = record["data"]
        observations = {row["id"]: row["name"] for row in workspace.list("observation", record["parent_id"])}
        with workspace.session() as session:
            titles = session.execute(select(Entity.id, Entity.data["title"].as_string(), Entity.name).where(
                Entity.kind == "job", Entity.id.in_(data["job_ids"]), Entity.deleted_at.is_(None),
            ))
            jobs = {job_id: title or name or None for job_id, title, name in titles}
        return ResultSetSummary(
            id=record["id"], created_at=record["created_at"],
            observations=[
                ResultSetObservation(id=key, name=observations.get(key), count=count)
                for key, count in data["coverage"].items()
            ],
            jobs=[ResultSetJob(id=key, title=jobs.get(key)) for key in data["job_ids"]],
            measurement_count=len(data["measurement_ids"]), conflict_count=len(data["conflicts"]),
        )


def result_matrix(workspace: Workspace, experiment_id: str) -> list[dict]:
    with workspace.lock:
        workspace.get("experiment", experiment_id)
        rows = list_measurements(workspace, experiment_id=experiment_id, latest=False)
        review_map = reviews(workspace, "analysis")
        buckets = defaultdict(list)
        for row in rows:
            buckets[(row["observation_id"], row["analysis_key"], row["job_id"])].append(row)
        jobs = {item["id"]: item["data"] for item in workspace.list("job")}
        plots = defaultdict(set)
        from ..plots import Plots

        for observation in workspace.list("observation", experiment_id):
            plots[observation["id"]] = {str(feature["id"]) for feature in
                                      Plots(workspace).collection(observation["id"])["features"]}
        output = []
        for (observation_id, variable, job_id), group in buckets.items():
            statuses = [disposition(row, review_map.get(row["id"])) for row in group]
            params = jobs.get(job_id, {}).get("params", {})
            requested = len((params.get("_plots") or {}).get("features") or group)
            missing = sum(row.get("value") is None for row in group) + max(requested - len(group), 0)
            output.append({
                "observation_id": observation_id, "analysis_key": variable, "job_id": job_id,
                "trait_label": group[0]["trait_label"],
                "expected": params.get("_expected_plot_count", len(plots[observation_id])),
                "requested": requested, "published": len(group), "missing": missing,
                "valid": sum(status["analysis_included"] for status in statuses),
                "excluded": sum(not status["analysis_included"] and row.get("value") is not None
                                for status, row in zip(statuses, group, strict=True)),
                "created_at": max(row.get("created_at") or "" for row in group),
            })
        return sorted(output, key=lambda row: (row["created_at"], row["job_id"]), reverse=True)


def trial_workflow(workspace: Workspace, experiment_id: str) -> dict:
    workspace.get("experiment", experiment_id)
    return {kind: [{"id": row["id"], "name": row["name"], "created_at": row["created_at"]}
                   for row in workspace.list(kind, experiment_id)[-50:]]
            for kind in ("trial_layout", "trial_assignment", "plot_comparison", "measurement_batch",
                         "phenotype_result_set", "field_book", "field_pairing", "selection_set")}
