from __future__ import annotations

import hashlib
import json

from ..analysis.schemas import AnalysisRequest, AnalysisView, ReportRequest, ReportView
from ..analysis.statistics import selected_traits
from ..core import UserError, now, uid
from ..db import Entity, Workspace
from ..phenotyping.identity import latest_complete_jobs, measurement_identity, measurement_unit
from ..plot_dependencies import content_version, geometry_issue, geometry_version
from ..plots import Plots
from ..workflow_models import AnalysisScope
from .trial_design import latest

TITLES = {
    "correlation": "相关性分析", "regression": "回归分析", "trend": "生长趋势",
    "distribution": "品种分布", "screen": "表型筛选", "geodetector": "地理探测器",
}


def _digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def prepare_analysis(workspace: Workspace, body: AnalysisRequest, *, purpose: str = "analysis",
                     trait_override: list[str] | None = None) -> dict:
    """Bind immutable measurements before a Job leaves the request context."""
    with workspace.lock:
        observations = []
        for identifier in body.observation_ids:
            record = workspace.get("observation", identifier)
            observations.append({
                "id": identifier, "experiment_id": record["parent_id"], "name": record["name"],
                "observed_at": record["data"].get("observed_at", ""),
                "growth_stage": (record["data"].get("growth_stage") or "").strip(),
                "plot_revision": record["data"].get("plot_revision", 0),
                "revision": record["updated_at"],
            })
        traits = trait_override or selected_traits(body)
        if len({row["experiment_id"] for row in observations}) != 1:
            raise UserError("请选择同一试验内的观测", "mixed_experiments")
        records = [row["data"] | measurement_identity(row["data"])
                   | {"id": row["id"], "created_at": row["created_at"]}
                   for row in workspace.list("trait_measurement")
                   if row["data"]["observation_id"] in body.observation_ids]
        experiment_id = observations[0]["experiment_id"]
        result_set = None
        if body.result_set_id:
            result_set = workspace.get("phenotype_result_set", body.result_set_id)
            if result_set["parent_id"] != experiment_id:
                raise UserError("成果集合不属于所选试验", "mixed_experiments")
            ids = set(result_set["data"]["measurement_ids"])
            records = [row for row in records if row["id"] in ids]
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
            if any(not measurement_unit(row) or (purpose == "selection" and measurement_unit(row) == "source")
                   for row in compatible):
                raise UserError("所选指标缺少单位", "measurement_unit_missing")
            selector_rows.extend(row | {"analysis_trait": trait, "unit": measurement_unit(row)}
                                 for row in compatible)
        records = selector_rows
        if not body.measurement_job_ids and not result_set:
            records = latest_complete_jobs(records, "analysis_trait")
        if not records:
            raise UserError("所选观测尚无表型测量结果", "measurement_missing")
        if len(records) > 100000:
            raise UserError("本次测量数量过多，请减少观测或指标范围", "analysis_too_large")
        from .elevation import height_dependency_flags
        from .phenotyping import current_source
        from .workflow_results import disposition, reviews

        review_map = reviews(workspace, purpose)
        datasets = {row["id"]: row for row in workspace.list("dataset")}
        layout = latest(workspace, "trial_layout", experiment_id)
        assignment = latest(workspace, "trial_assignment", experiment_id)
        links = {row["plot_id"]: row for row in (layout or {}).get("data", {}).get("links", [])
                 if row["state"] == "matched"}
        assignments = {row["trial_plot_uid"]: row
                       for row in (assignment or {}).get("data", {}).get("records", [])}
        historical = bool(body.measurement_job_ids) and purpose == "analysis"
        sources = {}
        rows = records
        for observation in observations:
            observation_rows = [row for row in rows if row["observation_id"] == observation["id"]]
            available = {row["analysis_trait"] for row in observation_rows}
            if set(traits) - available and purpose != "selection":
                raise UserError(f"观测“{observation['name']}”缺少所选指标", "measurement_missing")
            collection = Plots(workspace).collection(observation["id"])
            features = {str(feature["id"]): feature for feature in collection["features"]}
            versions = {identifier: geometry_version(feature["geometry"], collection["crs"])
                        for identifier, feature in features.items()}
            layout_version = content_version(versions) if any(
                row.get("ground_layout_version") for row in observation_rows) else None
            observation["plot_count"] = len(features)
            if purpose == "selection":
                observation["selection_plots"] = [
                    {"id": identifier, "code": feature["properties"]["plot_code"],
                     "geometry_version": versions[identifier], "geometry": feature["geometry"]}
                    for identifier, feature in features.items()
                ]
                observation["plot_crs"] = collection["crs"]
            for row in observation_rows:
                identifier = row["plot_id"]
                issue = geometry_issue(row, collection["revision"], versions.get(identifier))
                if issue and not row.get("geometry_version") and not historical:
                    raise UserError(f"观测“{observation['name']}”的小区已修改，历史测量缺少几何版本，请重新解析",
                                    "stale_measurements", 409)
                flags = list(row.get("qc", []))
                if issue:
                    flags.append(issue)
                dataset_id = row.get("dataset_id")
                if dataset_id and row.get("source_dependency"):
                    if dataset_id not in sources:
                        sources[dataset_id] = current_source(workspace, datasets[dataset_id]) if (
                            dataset_id in datasets) else None
                    if sources[dataset_id] != row["source_dependency"]:
                        flags.append("source_changed" if sources[dataset_id] else "source_deleted")
                if row["trait"] == "plant_height":
                    flags = list(dict.fromkeys(flags + height_dependency_flags(
                        workspace, row, layout_version, datasets, sources)))
                row["qc"] = flags
                row.update(disposition(row, review_map.get(row["id"]), historical=historical))
                link = links.get(identifier)
                if link and versions.get(identifier) == link["geometry_version"]:
                    row["trial_plot_uid"] = link["trial_plot_uid"]
                if not historical and not issue and identifier in features:
                    properties = features[identifier]["properties"]
                    row["analysis_plot_code"] = properties["plot_code"]
                    current_assignment = assignments.get(row.get("trial_plot_uid"))
                    row["analysis_properties"] = properties | (
                        {"material_id": current_assignment["material_id"],
                         "variety": current_assignment.get("material_name") or current_assignment["raw"]["material_id"]}
                        if current_assignment else {}
                    )
                    row["analysis_properties_version"] = content_version(row["analysis_properties"])
        project = workspace.list("project")[0]
        job_ids = sorted({row["job_id"] for row in rows})
        scope = AnalysisScope(workspace_id=project["id"], experiment_id=experiment_id,
                              observation_ids=body.observation_ids, result_set_id=body.result_set_id,
                              measurement_job_ids=job_ids,
                              variable_ids=sorted({row["variable_id"] for row in rows}),
                              method_signatures=sorted({row["method_signature"] for row in rows}),
                              layout_version_id=layout["id"] if layout else None,
                              assignment_version_id=assignment["id"] if assignment else None,
                              comparison_axis="observation_and_treatment" if purpose == "selection" else "observation",
                              review_snapshot=content_version({row["id"]: row["quality_review"] for row in rows}))
        snapshot = {"measurements": rows, "observations": observations,
                    "scope": scope.model_dump(),
                    "project": {"id": project["id"], "name": project["name"]}}
        return {
            "request": body.model_dump(), "_snapshot": snapshot,
            "snapshot_sha256": _digest(snapshot),
            "measurement_job_ids": job_ids,
        }


def submit_analysis(workspace: Workspace, jobs, body: AnalysisRequest, *,
                    operation_key: str | None = None, owner_run_id: str | None = None,
                    request_hash: str | None = None) -> dict:
    with workspace.lock:
        params = prepare_analysis(workspace, body)
        if body.preflight_token and body.preflight_token != params["snapshot_sha256"]:
            raise UserError("分析范围或质控记录在预检后已更新", "revision_conflict", 409)
        if request_hash:
            params["_agent_request_hash"] = request_hash
        return jobs.submit("analysis", body.title or TITLES[body.kind], params,
                           operation_key=operation_key, owner_run_id=owner_run_id)


def analysis_readiness(workspace: Workspace, body: AnalysisRequest) -> dict:
    prepared = prepare_analysis(workspace, body)
    snapshot = prepared["_snapshot"]
    rows = snapshot["measurements"]
    methods = {}
    for row in rows:
        info = methods.setdefault(row["analysis_trait"], {
            "method_signature": row["method_signature"], "unit": row["unit"], "datasets": set(),
            "unverified": row["unit"] == "source",
        })
        info["datasets"].add(row.get("dataset_id"))
        info["unverified"] |= bool({"custom_formula_unvalidated", "agricultural_accuracy_unverified"}
                                   .intersection(row["qc"]))
    compatibility = {
        key: {"method_signature": info["method_signature"], "unit": info["unit"],
              "state": "review_required" if info["unverified"] or len(info["datasets"]) > 1 else "compatible",
              "reason": "跨源标定或适用性待核验" if info["unverified"] or len(info["datasets"]) > 1 else None}
        for key, info in methods.items()
    }
    return {"scope": snapshot["scope"], "token": prepared["snapshot_sha256"],
            "measurement_count": len(rows), "usable": sum(row["analysis_included"] for row in rows),
            "jobs": prepared["measurement_job_ids"], "compatibility": compatibility}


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
    from .selection import selection_revisions
    from .trial_design import version_view

    with workspace.lock:
        analyses = [read_analysis(workspace, identifier).model_dump()
                    for identifier in dict.fromkeys(body.analysis_ids)]
        selections = [version_view(workspace.get("selection_set", identifier))
                      | {"decisions": selection_revisions(workspace, identifier)}
                      for identifier in dict.fromkeys(body.selection_ids)]
        return {"request": body.model_dump(), "_analyses": analyses, "_selections": selections,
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
