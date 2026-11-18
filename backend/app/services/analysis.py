from __future__ import annotations

import hashlib
import json

from ..analysis.schemas import AnalysisRequest, AnalysisView, ReportRequest, ReportView
from ..analysis.statistics import selected_traits
from ..core import UserError, now, uid
from ..db import Entity, Workspace
from ..phenotyping.identity import latest_complete_jobs, measurement_identity, measurement_unit

TITLES = {
    "correlation": "相关性分析", "regression": "回归分析", "trend": "生长趋势",
    "distribution": "品种分布", "screen": "表型筛选", "geodetector": "地理探测器",
}


def _digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def prepare_analysis(workspace: Workspace, body: AnalysisRequest) -> dict:
    """Bind immutable measurements before a Job leaves the request context."""
    with workspace.lock:
        observations = []
        for identifier in body.observation_ids:
            record = workspace.get("observation", identifier)
            observations.append({
                "id": identifier, "experiment_id": record["parent_id"], "name": record["name"],
                "observed_at": record["data"].get("observed_at", ""),
                "plot_revision": record["data"].get("plot_revision", 0),
                "revision": record["updated_at"],
            })
        traits = selected_traits(body)
        if len({row["experiment_id"] for row in observations}) != 1:
            raise UserError("请选择同一试验内的观测", "mixed_experiments")
        records = [row["data"] | measurement_identity(row["data"])
                   | {"id": row["id"], "created_at": row["created_at"]}
                   for row in workspace.list("trait_measurement")
                   if row["data"]["observation_id"] in body.observation_ids]
        if body.measurement_job_ids:
            for job_id in body.measurement_job_ids:
                job = workspace.get("job", job_id)["data"]
                if job["state"] != "succeeded":
                    raise UserError("只能分析已完成的解析作业", "measurement_job_unfinished")
            records = [row for row in records if row["job_id"] in body.measurement_job_ids]
        selector_rows = []
        selected_keys = set()
        for trait in traits:
            exact = [row for row in records if row["analysis_key"] == trait]
            compatible = exact or [row for row in records if row["trait"] == trait]
            keys = {row["analysis_key"] for row in compatible}
            if len(keys) > 1:
                raise UserError("所选指标包含不同变量或方法，请选择明确的指标方法",
                                "ambiguous_measurement_method", 409)
            if keys & selected_keys:
                raise UserError("同一个指标方法被重复选择", "duplicate_measurement_method")
            selected_keys.update(keys)
            if any(not measurement_unit(row) for row in compatible):
                raise UserError("所选指标缺少单位", "measurement_unit_missing")
            selector_rows.extend(row | {"analysis_trait": trait, "unit": measurement_unit(row)}
                                 for row in compatible)
        records = selector_rows
        if not body.measurement_job_ids:
            records = latest_complete_jobs(records, "analysis_trait")
        if not records:
            raise UserError("所选观测尚无表型测量结果", "measurement_missing")
        if len(records) > 100000:
            raise UserError("本次测量数量过多，请减少观测或指标范围", "analysis_too_large")
        rows = records
        for observation in observations:
            observation_rows = [row for row in rows if row["observation_id"] == observation["id"]]
            available = {row["analysis_trait"] for row in observation_rows}
            if set(traits) - available:
                raise UserError(f"观测“{observation['name']}”缺少所选指标", "measurement_missing")
            if not body.measurement_job_ids and any(
                row.get("plot_revision") != observation["plot_revision"] for row in observation_rows
            ):
                raise UserError(f"观测“{observation['name']}”的小区已修改，请重新解析后再分析；"
                                "复查历史结果须明确选择解析作业", "stale_measurements", 409)
        project = workspace.list("project")[0]
        snapshot = {"measurements": rows, "observations": observations,
                    "project": {"id": project["id"], "name": project["name"]}}
        return {
            "request": body.model_dump(), "_snapshot": snapshot,
            "snapshot_sha256": _digest(snapshot),
            "measurement_job_ids": sorted({row["job_id"] for row in rows}),
        }


def submit_analysis(workspace: Workspace, jobs, body: AnalysisRequest, *,
                    operation_key: str | None = None, owner_run_id: str | None = None,
                    request_hash: str | None = None) -> dict:
    with workspace.lock:
        params = prepare_analysis(workspace, body)
        if request_hash:
            params["_agent_request_hash"] = request_hash
        return jobs.submit("analysis", body.title or TITLES[body.kind], params,
                           operation_key=operation_key, owner_run_id=owner_run_id)


def list_analyses(workspace: Workspace) -> list[AnalysisView]:
    return [AnalysisView.model_validate(row["data"]) for row in workspace.list("analysis")]


def read_analysis(workspace: Workspace, identifier: str) -> AnalysisView:
    view = AnalysisView.model_validate(workspace.get("analysis", identifier)["data"])
    if view.observations:
        return view
    try:
        job = workspace.get("job", view.job_id)["data"]
    except UserError as error:
        if error.status != 404:
            raise
        return view
    snapshot = job.get("params", {}).get("_snapshot") or {}
    if not snapshot or _digest(snapshot) != view.snapshot_sha256:
        return view
    return AnalysisView.model_validate(view.model_dump() | {
        "observations": snapshot.get("observations", []),
    })


def prepare_report(workspace: Workspace, body: ReportRequest) -> dict:
    with workspace.lock:
        analyses = [read_analysis(workspace, identifier).model_dump()
                    for identifier in dict.fromkeys(body.analysis_ids)]
        return {"request": body.model_dump(), "_analyses": analyses,
                "_project": workspace.list("project")[0]["name"]}


def submit_report(workspace: Workspace, jobs, body: ReportRequest, *,
                  operation_key: str | None = None, owner_run_id: str | None = None,
                  request_hash: str | None = None) -> dict:
    with workspace.lock:
        params = prepare_report(workspace, body)
        if request_hash:
            params["_agent_request_hash"] = request_hash
        return jobs.submit("report", body.title, params,
                           operation_key=operation_key, owner_run_id=owner_run_id)


def list_reports(workspace: Workspace) -> list[ReportView]:
    return [ReportView.model_validate(row["data"]) for row in workspace.list("report")]


def publish_analysis(workspace: Workspace, session, job_id: str, job_data: dict,
                     payload: dict) -> None:
    view = AnalysisView.model_validate(payload["analysis"])
    stamp = now()
    session.add(Entity(id=view.id, kind="analysis", parent_id=job_id, name=view.title,
                       data=view.model_dump(), created_at=stamp, updated_at=stamp))
    payload["analysis_id"] = view.id
    workspace.audit(session, "analysis.output", view.id,
                    {"job_id": job_id, "snapshot_sha256": view.snapshot_sha256})


def publish_report(workspace: Workspace, session, job_id: str, job_data: dict,
                   payload: dict) -> None:
    view = ReportView.model_validate(payload["report"])
    stamp = now()
    session.add(Entity(id=view.id, kind="report", parent_id=job_id, name=view.title,
                       data=view.model_dump(), created_at=stamp, updated_at=stamp))
    payload["report_id"] = view.id
    workspace.audit(session, "report.output", view.id, {"job_id": job_id})


def output_identifier(params: dict) -> str:
    return params.get("_job_id") or uid()
