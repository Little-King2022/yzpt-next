"""Agent import tools: metadata writes and durable Jobs, never direct database scripts."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.step_persistence import annotate_tool_effect

from .. import schemas as s
from ..core import UserError
from ..db import Entity
from ..services.importing import ensure_experiment, ensure_observation, submit_import
from .compute import operation_key
from .context import AgentDependencies


def import_tools() -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies](max_retries=3)

    @tools.tool
    def list_import_directory(ctx: RunContext[AgentDependencies], path: str, offset: int = 0) -> dict:
        """List 100 entries in a user-specified absolute source directory, outside the workspace.

        Traverse returned subdirectories explicitly; roles/dates are not inferred from file counts.
        This reads names and stat only and does not authorize unrelated directories.
        """
        from ..services.import_inspection import list_import_directory as listing

        ctx.deps.check_binding()
        try:
            return listing(path, offset)
        except (UserError, OSError) as error:
            raise ModelRetry("无法读取源目录，请核对路径与权限") from error

    @tools.tool
    def inspect_import_source(ctx: RunContext[AgentDependencies], path: str) -> dict:
        """Read TIFF headers or vector metadata/sidecars; no raster pixels or feature geometries.

        Use actual bands/CRS and file family to resolve the import manifest. No guessed dates,
        DSM vertical datum or spectral band semantics. Vector masks still need a save step.
        """
        from ..services.import_inspection import inspect_import_source as inspect

        ctx.deps.check_binding()
        try:
            return inspect(path)
        except Exception as error:
            raise ModelRetry("无法读取源数据元数据，请核对格式、路径和文件族") from error

    @tools.tool
    def audit_import_observation(ctx: RunContext[AgentDependencies], observation_id: str) -> dict:
        """Audit saved plot geometry/counts, import Job states, files, RGB preview and stacking.

        Returns bounded summaries without geometries. This does NOT verify GUI rendering,
        cross-date source identity, pixel registration or DSM vertical datum.
        """
        from ..services.import_inspection import audit_import_observation as audit

        ctx.deps.check_binding()
        return audit(ctx.deps.workspace, ctx.deps.plots, observation_id)

    @tools.tool
    def arrange_observation_rasters(ctx: RunContext[AgentDependencies], observation_id: str,
                                    dataset_ids: list[str]) -> dict:
        """Set an observation's complete raster order, TOP TO BOTTOM, by actual dataset IDs.

        For the user's requested RGB overview, put RGB above DSM. This only changes display order;
        it never imports again, changes pixels, or replaces plots. Read actual datasets first.
        """
        from ..services.presentation import arrange_raster_layers

        ctx.deps.check_binding()
        try:
            records = arrange_raster_layers(ctx.deps.workspace, observation_id, dataset_ids,
                                            run_id=ctx.run_id or ctx.deps.run_id)
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {"observation_id": observation_id, "top_to_bottom": [
            {"id": row["id"], "data_role": row["data"].get("meta", {}).get("data_role"),
             "order": row["data"]["style"]["order"]} for row in records]}

    @tools.tool
    def read_import_context(ctx: RunContext[AgentDependencies], offset: int = 0) -> dict:
        """Read existing experiments, sensor profiles, observations and 100 datasets per page."""
        ctx.deps.check_binding()
        ws = ctx.deps.workspace
        datasets = ws.list("dataset")
        offset = max(0, offset)
        return {"experiments": ws.list("experiment"), "sensors": ws.list("sensor"),
                "observations": ws.list("observation"), "datasets": datasets[offset:offset + 100],
                "next_offset": offset + 100 if offset + 100 < len(datasets) else None}

    @tools.tool
    def ensure_import_experiment(ctx: RunContext[AgentDependencies], request: s.ExperimentInput) -> dict:
        """Create or reuse an experiment by code/name; never overwrite an existing experiment."""
        ctx.deps.check_binding()
        return ensure_experiment(ctx.deps.workspace, request)

    @tools.tool
    def ensure_daily_observation(ctx: RunContext[AgentDependencies], experiment_id: str,
                                 observed_on: date, sensor_profile_id: str,
                                 name: str | None = None) -> dict:
        """Create/reuse ONE observation per calendar date in an experiment, for multiple images."""
        ctx.deps.check_binding()
        try:
            return ensure_observation(ctx.deps.workspace, experiment_id, observed_on,
                                      sensor_profile_id, name)
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    async def submit_data_import(ctx: RunContext[AgentDependencies], path: str, observation_id: str,
                                 data_role: Literal["rgb", "dsm", "dtm", "plot_mask"],
                                 source_group: str | None = None) -> s.JobView:
        """Import an authorized local raster through the shared durable import Job.

        Use an absolute path in the source folder supplied by the user. Original files stay read-only.
        Preserve data_role and pair related images with source_group. Call await_jobs for the result.
        For a vector plot mask use submit_plot_mask_import, not this raster tool.
        """
        ctx.deps.check_binding()
        if not Path(path).is_absolute():
            raise ModelRetry("请使用用户指定数据目录中的绝对文件路径")
        key = operation_key(ctx)
        await annotate_tool_effect(ctx.deps.step_store, ctx, idempotency_key=key)
        try:
            result = submit_import(ctx.deps.workspace, ctx.deps.jobs,
                s.ImportInput(path=path, observation_id=observation_id), operation_key=key,
                owner_run_id=ctx.run_id or ctx.deps.run_id, data_role=data_role,
                source_group=source_group)
        except UserError as error:
            raise ModelRetry(error.title) from error
        await annotate_tool_effect(ctx.deps.step_store, ctx, idempotency_key=key,
                                   effect_summary=json.dumps({"job_id": result["id"]}))
        return s.JobView.model_validate(result)

    @tools.tool
    async def submit_plot_mask_import(ctx: RunContext[AgentDependencies], path: str,
                                      observation_id: str) -> s.JobView:
        """Read a user-authorized polygon mask in a durable vector_import Job and retain its source.

        After success, call save_imported_plot_mask to save digital plots. This tool alone only
        stages the validated collection. Reuse the same mask for each observation when appropriate.
        """
        deps = ctx.deps
        deps.check_binding()
        source = Path(path).resolve()
        if not Path(path).is_absolute() or not source.is_file():
            raise ModelRetry("请使用用户指定数据目录中存在的绝对矢量文件路径")
        deps.workspace.get("observation", observation_id)
        stat = source.stat()
        signature = {"path": str(source), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
        for job in deps.jobs.list():
            if (job["type"] == "vector_import" and job["state"] in {"queued", "running", "succeeded"}
                and job["params"].get("observation_id") == observation_id
                and job["params"].get("source_signature") == signature):
                return s.JobView.model_validate(job)
        key = operation_key(ctx)
        await annotate_tool_effect(deps.step_store, ctx, idempotency_key=key)
        result = deps.jobs.submit("vector_import", "导入小区", {
            "path": str(source), "observation_id": observation_id, "retain_source": True,
            "source_signature": signature}, operation_key=key, owner_run_id=ctx.run_id or deps.run_id)
        await annotate_tool_effect(deps.step_store, ctx, idempotency_key=key,
                                   effect_summary=json.dumps({"job_id": result["id"]}))
        return s.JobView.model_validate(result)

    @tools.tool
    def save_imported_plot_mask(ctx: RunContext[AgentDependencies], job_id: str,
                                field_name: str, field_code: str = "F01") -> dict:
        """Save a successful vector import into an EMPTY observation, preserving source attributes.

        Never replace saved plots or a manual draft. Standard plot codes are allocated by the
        existing Plots service from project/experiment/field codes; they are not inferred source IDs.
        Repeated application of the same Job is idempotent. Original feature IDs are retained.
        """
        deps = ctx.deps
        deps.check_binding()
        ws = deps.workspace
        with ws.lock:
            job = ws.get("job", job_id)["data"]
            if job["type"] != "vector_import" or job["state"] != "succeeded":
                raise ModelRetry("请先等待矢量导入作业成功")
            observation_id = job["params"]["observation_id"]
            obs = ws.get("observation", observation_id)
            marker = obs["data"].get("imported_plot_job")
            if marker == job_id:
                return {"observation_id": observation_id, "already_saved": True,
                        "plot_count": len(deps.plots.collection(observation_id)["features"])}
            if deps.plots.collection(observation_id)["features"] or ws.list("draft", observation_id):
                raise ModelRetry("观测已有小区或人工草稿，不能覆盖")
            collection = (job.get("result") or {}).get("pending")
            if not collection or not collection.get("features"):
                raise ModelRetry("作业没有可保存的小区")
            field_body = s.FieldInput(observation_id=observation_id, code=field_code,
                                      name=field_name, crs=collection["crs"])
            fields = [f for f in ws.list("field", observation_id) if f["code"] == field_code]
            field = fields[0] if fields else ws.add("field", field_body.model_dump(), observation_id)
            features = []
            for feature in collection["features"]:
                properties = dict(feature.get("properties") or {})
                properties.update(source="import", source_path=job["params"]["path"], source_job_id=job_id)
                if "id" in feature:
                    properties["source_feature_id"] = feature["id"]
                features.append({"type": "Feature", "geometry": feature["geometry"],
                                 "properties": properties})

            def mark_saved(session, revision):
                row = session.get(Entity, observation_id)
                row.data = row.data | {"imported_plot_job": job_id}

            try:
                result = deps.plots.save(s.PlotSave(observation_id=observation_id, field_id=field["id"],
                    crs=collection["crs"], revision=deps.plots.revision(observation_id), features=features),
                    actor="agent", run_id=ctx.run_id or deps.run_id, on_saved=mark_saved)
            except UserError as error:
                raise ModelRetry(error.title) from error
            return {"observation_id": observation_id, "job_id": job_id,
                    "plot_count": len(result["features"]), "revision": result["revision"]}

    return tools
