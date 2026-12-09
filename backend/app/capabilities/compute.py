from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.step_persistence import annotate_tool_effect

from ..agent.artifacts import register_file
from ..agent.native import NativeExecutionRequest, NativeExecutionResult, NativeExecutor
from ..agent.proposals import ProposalPatch, ProposalView
from ..core import UserError
from ..preprocess.tools import Request as PreprocessRequest
from ..schemas import CalibrationHeader, ElevationMetadata, JobView
from ..services.preprocessing import CORRECTION_TITLES, calibration_header, submit_preprocessing
from .context import AgentDependencies
from .corrections import register_correction_tools


class CapabilitySummary(BaseModel):
    capability_id: str
    version: str = "1"
    effect: Literal["read", "write", "compute"]
    execution: Literal["metadata", "job", "short_exec"]
    requirements: list[str]
    availability: Literal["available", "unavailable"] = "available"
    input_schema: dict = Field(default_factory=dict)
    output_schema: dict = Field(default_factory=dict)


class NativeToolResult(BaseModel):
    execution: NativeExecutionResult
    artifact_ids: list[str]


def _input_revision(
    deps: AgentDependencies, dataset_id: str, frozen: dict[str, str], supplied: str | None,
    derived: set[str], *, reference: bool, root_run: dict,
) -> str:
    revision = frozen.get(dataset_id)
    if revision is None:
        if dataset_id in derived and supplied:
            return supplied
        record = deps.workspace.get("dataset", dataset_id)
        if record["parent_id"] != deps.observation_id and reference and supplied:
            return supplied
        # Older paginated snapshots persisted only the first page. The root timestamp was
        # recorded under the same workspace lock; a later live revision cannot prove membership.
        if (record["parent_id"] == deps.observation_id and deps.context.get("next_offset") is not None
                and "extra_dataset_revisions" not in root_run and record["updated_at"] < root_run["created_at"]):
            revision = record["updated_at"]
        else:
            raise UserError("输入未绑定，请读取派生产物版本或创建新任务", "input_not_bound", 409)
    if supplied is not None and supplied != revision:
        raise UserError("输入版本与当前任务绑定的版本不同", "revision_conflict", 409)
    return revision


def capability_catalog() -> list[CapabilitySummary]:
    from pydantic import TypeAdapter

    from ..analysis.schemas import AnalysisRequest
    from ..legacy_models.schemas import LegacyModelRequest
    from ..phenotyping.schemas import MeasurementRequest
    from ..pointcloud.schemas import PointCloudRequest
    from ..raster_regression.schemas import RasterRegressionRequest
    from ..services.ordering import LayerArrange
    from ..services.presentation import RasterRenameRequest, RasterRenameResult

    return [
        CapabilitySummary(capability_id="skill_authoring", effect="write", execution="metadata",
                          requirements=["saved_project", "valid_skill_frontmatter", "expected_revision_for_update"]),
        CapabilitySummary(capability_id="science_extensions", effect="compute", execution="job",
                          requirements=["explicit_saved_inputs", "task_matched_model", "declared_units", "grouped_holdout_for_regression"],
                          input_schema=TypeAdapter(LegacyModelRequest | PointCloudRequest | RasterRegressionRequest).json_schema(),
                          output_schema=JobView.model_json_schema()),
        CapabilitySummary(capability_id="phenotyping", effect="compute", execution="job",
                          requirements=["saved_raster", "saved_plots", "verified_band_semantics"],
                          input_schema=MeasurementRequest.model_json_schema(),
                          output_schema=JobView.model_json_schema()),
        CapabilitySummary(capability_id="phenotype_analysis", effect="compute", execution="job",
                          requirements=["saved_measurements", "compatible_units", "explicit_observations"],
                          input_schema=AnalysisRequest.model_json_schema(),
                          output_schema=JobView.model_json_schema()),
        CapabilitySummary(capability_id="data_import", effect="write", execution="job",
                          requirements=["user_authorized_source_path", "saved_project"],
                          output_schema=JobView.model_json_schema()),
        CapabilitySummary(capability_id="plot_proposals", effect="compute", execution="metadata",
                          requirements=["bound_observation", "saved_plot_revision", "matching_draft_revision"],
                          input_schema=ProposalPatch.model_json_schema(),
                          output_schema=ProposalView.model_json_schema()),
        CapabilitySummary(capability_id="read_observation", effect="read", execution="metadata",
                          requirements=["saved_observation"]),
        CapabilitySummary(capability_id="list_observation_rasters", effect="read", execution="metadata",
                          requirements=["saved_project"]),
        CapabilitySummary(capability_id="set_raster_elevation_metadata", effect="write", execution="metadata",
                          requirements=["single_band_source", "documented_vertical_unit", "current_dataset_revision"],
                          input_schema=ElevationMetadata.model_json_schema()),
        CapabilitySummary(capability_id="rename_observation_rasters", effect="write", execution="metadata",
                          requirements=["explicit_raster_targets", "current_dataset_revisions"],
                          input_schema=RasterRenameRequest.model_json_schema(),
                          output_schema=TypeAdapter(list[RasterRenameResult]).json_schema()),
        CapabilitySummary(capability_id="read_display_order", effect="read", execution="metadata",
                          requirements=["saved_project"]),
        CapabilitySummary(capability_id="arrange_display_order", effect="write", execution="metadata",
                          requirements=["complete_id_list_top_to_bottom", "plots_token_for_plot_layer"],
                          input_schema=LayerArrange.model_json_schema()),
        CapabilitySummary(capability_id="submit_preprocessing", effect="compute", execution="job",
                          requirements=["saved_raster", "saved_observation", "matching_crs_and_bands"],
                          input_schema=PreprocessRequest.model_json_schema(),
                          output_schema=JobView.model_json_schema()),
        CapabilitySummary(capability_id="execute_native", effect="compute", execution="short_exec",
                          requirements=["native_python_or_powershell", "max_30_seconds"],
                          input_schema=NativeExecutionRequest.model_json_schema(),
                          output_schema=NativeExecutionResult.model_json_schema()),
        CapabilitySummary(capability_id="submit_native_job", effect="compute", execution="job",
                          requirements=["explicit_runtime_limit", "native_environment"],
                          input_schema=NativeExecutionRequest.model_json_schema(),
                          output_schema=JobView.model_json_schema()),
    ]


def operation_key(ctx: RunContext[AgentDependencies]) -> str:
    if not ctx.tool_call_id:
        raise UserError("工具调用缺少执行编号", "tool_call_id_missing")
    return f"agent:{ctx.run_id or ctx.deps.run_id}:{ctx.tool_call_id}"


def agent_job_view(job: dict) -> JobView:
    """Keep immutable bulk input snapshots local, never in a model's tool response."""
    params = {key: value for key, value in job.get("params", {}).items() if not key.startswith("_")}
    result = job.get("result")
    if params.get("tool") in CORRECTION_TITLES:
        if points := params.pop("points", None):
            params["point_count"] = len(points)
        if result and result.get("datasets"):
            brief = []
            for dataset in result["datasets"]:
                diagnostics = dataset.get("meta", {}).get("provenance", {}).get("diagnostics", {})
                summary = {k: v for k, v in diagnostics.items() if k not in {"residuals", "matching", "bands"}}
                if diagnostics.get("bands"):
                    summary["bands"] = diagnostics["bands"][:32]
                    summary["band_count"] = len(diagnostics["bands"])
                if matching := diagnostics.get("matching"):
                    summary["matching"] = {k: v for k, v in matching.items() if k != "points"}
                brief.append({"id": dataset["id"], "name": dataset["name"], "diagnostics": summary})
            result = result | {"datasets": brief}
    if str(params.get("op", "")).startswith("image_study_"):
        params.pop("rows", None)
        if isinstance(request := params.get("request"), dict) and "script" in request:
            params["request"] = {key: value for key, value in request.items() if key != "script"}
            params["request"]["script_sha256"] = hashlib.sha256(request["script"].encode()).hexdigest()
        if isinstance(source := params.get("source"), dict):
            params["source"] = {key: source[key] for key in ("id", "name", "kind", "image_count") if key in source}
    if isinstance(result, dict) and isinstance(study := result.get("study"), dict):
        brief = {key: study[key] for key in ("id", "name", "kind", "image_count", "subject_count", "source_study_id")
                 if key in study}
        result = {"op": "image_study", "study_id": study["id"], "study": brief,
                  "summary": {"file_count": len(study.get("files", [])),
                              "next_tool": "read_image_study"}}
    if job["type"] == "cv" and isinstance(result, dict):
        references = {}
        for key, id_field in (
            ("cv_dataset", "dataset_id"),
            ("annotation", "annotation_set_id"),
            ("candidate", "candidate_id"),
            ("evaluation", "evaluation_id"),
            ("feature_set", "feature_set_id"),
            ("applicability", "check_id"),
        ):
            record = result.get(key)
            if isinstance(record, dict) and record.get("id"):
                references[id_field] = record["id"]
        if references:
            result = result | {"summary": (result.get("summary") or {}) | references}
    return JobView.model_validate(job | {"params": params, "result": result})


def compute_tools() -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def read_calibration_header(ctx: RunContext[AgentDependencies], dataset_id: str) -> CalibrationHeader:
        """Read band order, alpha, stored scale/offset, units and known physical quantity before correction."""
        ctx.deps.check_binding()
        try:
            return calibration_header(ctx.deps.workspace, dataset_id)
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    async def submit_preprocess(
        ctx: RunContext[AgentDependencies], request: PreprocessRequest,
        input_revisions: dict[str, str] | None = None,
    ) -> JobView:
        """Submit an implemented preprocessing operation through the same service as Classic.

        Returns a persistent Job reference. Call await_jobs to continue when the Job finishes.
        For raster corrections use calibrate_raster, correct_atmosphere, correct_geometry or
        register_raster. These expose the individual methods and their physical inputs directly.
        """
        deps = ctx.deps
        deps.check_binding()
        if not deps.observation_id or not deps.context:
            raise ModelRetry("任务尚未绑定观测，请选择观测后创建新任务")
        if deps.observation_id and request.params.observation_id != deps.observation_id:
            raise ModelRetry("该任务绑定其他观测，请使用已绑定观测")
        digest = hashlib.sha256(request.model_dump_json().encode()).hexdigest()
        existing = next((job for job in deps.jobs.list() if (
            job.get("owner_run_id") in deps.predecessor_ids
            and job.get("params", {}).get("_agent_request_hash") == digest
        )), None)
        if existing:
            return agent_job_view(existing)
        key = operation_key(ctx)
        await annotate_tool_effect(deps.step_store, ctx, idempotency_key=key)
        try:
            with deps.workspace.lock:
                deps.check_binding()
                revisions = {}
                observation_revision = None
                plot_revision = None
                if deps.context and deps.observation_id:
                    observation_revision = deps.context["revision"]
                    plot_revision = deps.context.get("plot_revision", 0)
                    allowed_owners = {ctx.run_id or deps.run_id, deps.run_id, *deps.predecessor_ids}
                    from ..agent.repository import AgentRepository

                    repository = AgentRepository(deps.workspace)
                    current_run = repository.get_run(ctx.run_id or deps.run_id)
                    root_id = current_run["root_run_id"]
                    root_run = current_run if current_run["id"] == root_id else repository.get_run(root_id)
                    allowed_owners.update(repository.run_ids_in_root(root_id))
                    frozen = {dataset["id"]: dataset["revision"] for dataset in deps.context.get("datasets", [])}
                    frozen.update(root_run.get("extra_dataset_revisions", {}))
                    derived = set()
                    for job in deps.jobs.list():
                        if job.get("owner_run_id") in allowed_owners and job["state"] == "succeeded":
                            result = job.get("result") or {}
                            derived.update(result.get("dataset_ids", []))
                            if result.get("dataset_id"):
                                derived.add(result["dataset_id"])
                    for index, item in enumerate(request.params.inputs):
                        if item.dataset_id:
                            revisions[item.dataset_id] = _input_revision(
                                deps, item.dataset_id, frozen, (input_revisions or {}).get(item.dataset_id),
                                derived, reference=request.params.tool == "registration" and index == 1,
                                root_run=root_run,
                            )
                result = submit_preprocessing(
                    deps.workspace, deps.jobs, deps.access, deps.plots, request,
                    operation_key=key, owner_run_id=ctx.run_id or deps.run_id, request_hash=digest,
                    observation_revision=observation_revision, dataset_revisions=revisions,
                    plot_revision=plot_revision,
                )
            await annotate_tool_effect(
                deps.step_store, ctx, idempotency_key=key,
                effect_summary=json.dumps({"job_id": result["id"]}),
            )
            return agent_job_view(result)
        except UserError as error:
            raise ModelRetry(error.title) from error

    register_correction_tools(tools, submit_preprocess)

    @tools.tool
    def read_job(ctx: RunContext[AgentDependencies], job_id: str) -> JobView:
        """Read actual persistent Job state and result references."""
        ctx.deps.check_binding()
        try:
            return agent_job_view(ctx.deps.workspace.get("job", job_id)["data"])
        except UserError as error:
            raise ModelRetry("请传入已受理作业的 Job ID：" + error.title) from error

    @tools.tool
    async def execute_native(
        ctx: RunContext[AgentDependencies], script: str,
        language: Literal["python", "powershell"] = "python",
        timeout_seconds: float = Field(default=30, gt=0, le=30),
    ) -> NativeToolResult:
        """Run a short native helper script and retain script/log manifests.

        Runs under the current Windows user. Known long work, raster processing and training
        must use submit_native_job from the start. A timeout never restarts as a second Job.
        Model credentials are not included in the process environment.
        """
        ctx.deps.check_binding()
        key = operation_key(ctx)
        await annotate_tool_effect(ctx.deps.step_store, ctx, idempotency_key=key)
        executor = NativeExecutor(ctx.deps.workspace.require())
        result = await executor.execute_async(NativeExecutionRequest(
            run_id=ctx.run_id or ctx.deps.run_id, language=language, script=script,
            timeout_seconds=timeout_seconds,
        ))
        artifact_ids = []
        for relative, kind in (
            (result.script_ref, "script"), (result.manifest_ref, "execution_manifest"),
            (result.stdout.path if result.stdout else None, "stdout"),
            (result.stderr.path if result.stderr else None, "stderr"),
        ):
            if relative:
                artifact_ids.append(register_file(
                    ctx.deps.workspace, ctx.run_id or ctx.deps.run_id,
                    ctx.deps.workspace.require() / relative, kind,
                )["id"])
        await annotate_tool_effect(
            ctx.deps.step_store, ctx, idempotency_key=key,
            effect_summary=json.dumps({"execution_id": result.execution_id,
                                       "manifest_ref": result.manifest_ref}),
        )
        return NativeToolResult(execution=result, artifact_ids=artifact_ids)

    @tools.tool
    async def submit_native_job(
        ctx: RunContext[AgentDependencies], script: str,
        language: Literal["python", "powershell"] = "python",
        max_runtime_seconds: float = Field(default=300, gt=0, le=86400),
    ) -> JobView:
        """Submit long native code as a supervised persistent Job; returns before execution."""
        ctx.deps.check_binding()
        request_digest = hashlib.sha256(json.dumps({
            "script": script, "language": language, "max_runtime_seconds": max_runtime_seconds,
        }, sort_keys=True).encode()).hexdigest()
        existing = next((job for job in ctx.deps.jobs.list() if (
            job.get("owner_run_id") in ctx.deps.predecessor_ids and job["type"] == "native_exec"
            and job.get("params", {}).get("_agent_request_hash") == request_digest
        )), None)
        if existing:
            return agent_job_view(existing)
        key = operation_key(ctx)
        await annotate_tool_effect(ctx.deps.step_store, ctx, idempotency_key=key)
        request = NativeExecutionRequest(
            run_id=ctx.run_id or ctx.deps.run_id, language=language, script=script,
            timeout_seconds=max_runtime_seconds,
        )
        job = ctx.deps.jobs.submit(
            "native_exec", "原生代码", request.model_dump() | {"_agent_request_hash": request_digest},
            operation_key=key, owner_run_id=ctx.run_id or ctx.deps.run_id,
        )
        await annotate_tool_effect(ctx.deps.step_store, ctx, idempotency_key=key,
                                   effect_summary=json.dumps({"job_id": job["id"]}))
        return agent_job_view(job)

    return tools
