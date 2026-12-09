"""MCP transports project the existing local services; no extra workspace is opened."""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path
from typing import Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from ..analysis.schemas import AnalysisRequest, AnalysisView, ReportRequest
from ..capabilities.compute import agent_job_view
from ..capabilities.context import ObservationRef, WorkspaceContext, workspace_context
from ..core import Access, UserError, inside
from ..cv.annotation_schemas import (
    AnnotationCheckRequest,
    AnnotationDiff,
    AnnotationHistory,
    AnnotationQueue,
    AnnotationSampleList,
    AnnotationSpec,
    AnnotationSpecView,
    SamplingRequest,
)
from ..cv.applicability import ApplicabilityRequest
from ..cv.embeddings import FeatureRequest
from ..cv.preview import MAX_OVERVIEW_SAMPLES, DatasetOverview, dataset_overview
from ..cv.registry import workshop
from ..cv.schemas import (
    DatasetImportRequest,
    DatasetInspectRequest,
    EvaluationRequest,
    RegisterRequest,
    ResumeRequest,
    SnapshotRequest,
    SplitRequest,
    TrainingRequest,
)
from ..cv.tasks import CvTaskCreate, CvTaskView
from ..db import Workspace
from ..jobs import Jobs, job_by_operation
from ..legacy_models.schemas import LegacyAlgorithmView, LegacyModelRequest
from ..phenotyping.schemas import AlgorithmView, MeasurementRequest, MeasurementView, RecipeView
from ..plots import Plots
from ..pointcloud.schemas import PointCloudInputView, PointCloudRequest
from ..preprocess.tools import Request as PreprocessRequest
from ..raster_regression.schemas import RasterRegressionRequest
from ..schemas import JobView
from ..services.observations import ObservationSummary, list_observations, observation_summary
from ..services.preprocessing import submit_preprocessing as shared_submit_preprocessing
from ..workflow_models import (
    BatchRequest,
    DecisionRequest,
    LayoutRequest,
    PairingRequest,
    ReadinessItem,
    ResultSetRequest,
    ReviewRequest,
    SelectionRequest,
    TableMapping,
    VersionedView,
)
from .mcp import MCPArtifactRef, MCPWorkspaceBinding
from .native import NativeExecutionRequest
from .private_paths import is_private_artifact_record
from .repository import payload_hash


def _expected_errors(function):
    @functools.wraps(function)
    def invoke(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except UserError as error:
            raise ToolError(
                json.dumps(
                    {
                        "status": "error",
                        "code": error.code,
                        "message": error.title,
                    },
                    ensure_ascii=False,
                )
            ) from error

    return invoke


class MCPExternalArtifactRef(MCPArtifactRef):
    local_path: str | None = None


class MCPMeasurementSummary(BaseModel):
    id: str
    plot_code: str
    observation_id: str
    dataset_id: str
    job_id: str
    trait: str
    trait_label: str
    analysis_key: str | None = None
    method_signature: str | None = None
    unit: str
    value: float | None
    value_text: str | None = None
    count: int
    valid_pixel_count: int
    qc: list[str]


def professional_job_view(job: dict) -> JobView:
    """Expose operation and result references, not worker input snapshots, geometry or local settings."""
    allowed_params = {
        "op", "tool", "task_id", "observation_id", "dataset_id", "split_id", "snapshot_id",
        "training_run_id", "evaluation_id", "candidate_id", "annotation_set_id", "resumed_from_job_id", "device",
    }
    request = job["params"]
    params = {key: value for key, value in request.items() if key in allowed_params
              and (value is None or isinstance(value, (str, int, float, bool)))}
    if job["type"] == "phenotyping":
        for key in ("algorithms", "band_map", "threshold", "min_valid_pixels", "shadow_threshold", "zonal_band"):
            if key in request:
                params[key] = request[key]
    if job["type"] == "cv" and request.get("op") == "train":
        recipe_fields = ("family", "model_size", "epochs", "imgsz", "batch", "device", "seed", "workers", "patience")
        params["recipe"] = {key: request["recipe"][key] for key in recipe_fields if key in request.get("recipe", {})}
        params["resume"] = bool(request.get("resume"))
    source = job.get("result")
    result = None
    if source is not None:
        result = {key: source[key] for key in ("analysis_id", "report_id", "algorithm_run_id", "dataset_id",
                                              "pointcloud_result_id", "regression_id") if key in source}
        summary = {key: value for key, value in (source.get("summary") or {}).items()
                   if isinstance(value, (int, float, bool))}
        for key in ("measurement_ids", "dataset_ids", "artifact_ids", "files"):
            if key in source:
                result[key] = source[key][:100]
                summary[key + "_total"] = len(source[key])
        result["summary"] = summary
        if job["type"] == "cv":
            for key in ("cv_dataset", "annotation", "candidate", "evaluation", "feature_set", "applicability"):
                if isinstance(source.get(key), dict):
                    result[key] = {"id": source[key].get("id")}
    return agent_job_view(job | {"params": params, "result": result, "process_identity": None, "error_detail": None})


def create_mcp_server(
    workspace: Workspace | None,
    jobs: Jobs | None,
    access: Access | None,
    plots: Plots | None,
    *,
    external: bool = False,
) -> MCPServer:
    """Build either the standard server or the external MCP tool catalog.

    A discovery-only catalog registers schemas without opening a workspace.
    """
    server = MCPServer(
        "yzpt-next",
        version="0.3.0",
        title="MCP Server" if external else "表型解析领域能力",
        instructions="Use saved object revisions and persistent Job references. "
        "Metadata is bounded; raster pixels remain local. Tools share Classic services.",
    )

    job_view = professional_job_view if external else agent_job_view

    def standard_tool(function):
        return function if external else server.tool()(function)

    def external_tool(function):
        return server.tool()(function) if external else function

    def project_job(job_id: str) -> dict:
        job = workspace.get("job", job_id)["data"]
        if external and job["type"] not in {
            "preprocess", "phenotyping", "analysis", "report", "legacy_models", "pointcloud_traits", "raster_regression",
        }:
            raise UserError("该作业不属于田间专业计算", "job_scope_mismatch", 403)
        return job

    def workshop_job(ws: Workspace, job_id: str) -> dict:
        job = ws.get("job", job_id)["data"]
        if job["type"] != "cv":
            raise UserError("该作业不属于模型工坊专业计算", "job_scope_mismatch", 403)
        return job

    def artifact_references(ws: Workspace, job_id: str) -> list[MCPExternalArtifactRef]:
        root = ws.require()
        references = []
        for item in ws.list("artifact", job_id):
            if is_private_artifact_record(root, item):
                continue
            reference = MCPExternalArtifactRef.model_validate(item["data"])
            if reference.path_rel:
                path = inside(root, reference.path_rel)
                if path.is_file():
                    reference.local_path = str(path)
            references.append(reference)
            if len(references) == 100:
                break
        return references

    def check_binding(binding: MCPWorkspaceBinding) -> None:
        actual = workspace.binding()
        if (
            binding.workspace_id != actual["workspace_id"]
            or binding.workspace_epoch != actual["workspace_epoch"]
        ):
            raise UserError("项目上下文已改变", "workspace_changed", 409)

    def check_operation_key(key: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
            raise UserError("操作编号无效", "invalid_operation_key")
        # Keep the original namespace so retries can recover jobs created by the earlier connector.
        return ("workbuddy:" if external else "mcp:") + key

    @standard_tool
    @_expected_errors
    def discover_capabilities() -> list[dict]:
        """Discover implemented capabilities exposed by this domain MCP adapter."""
        from ..capabilities.compute import capability_catalog

        exposed = {"read_observation", "submit_preprocessing", "submit_native_job",
                   "phenotyping", "phenotype_analysis", "science_extensions"}
        return [item.model_dump() for item in capability_catalog() if item.capability_id in exposed]

    if external:
        @server.tool(name="discover_capabilities")
        async def discover_professional_tools() -> list[dict]:
            """List the actual field and workshop tools available in this connection."""
            return [{"capability_id": item.name, "description": item.description} for item in await server.list_tools()]

    @server.tool()
    @_expected_errors
    def read_workspace_binding() -> MCPWorkspaceBinding:
        """Read persistent workspace identity and the current open-lifecycle epoch."""
        return MCPWorkspaceBinding.model_validate(workspace.binding())

    @standard_tool
    @_expected_errors
    def read_workspace_context(offset: int = 0) -> WorkspaceContext:
        """Read bounded saved observation references, without raster pixels."""
        with workspace.lock:
            project = workspace.list("project")[0]
            observations = list_observations(workspace)
            start = max(offset, 0)
            page = observations[start : start + 50]
            return WorkspaceContext(
                project_id=project["id"],
                project_name=project["name"],
                observation_id=None,
                observations=[
                    ObservationRef(
                        id=item["id"],
                        name=item["name"],
                        experiment_id=item["parent_id"],
                        revision=item["updated_at"],
                    )
                    for item in page
                ],
                observation_count=len(observations),
                next_offset=start + len(page) if start + len(page) < len(observations) else None,
            )

    @_expected_errors
    def read_professional_workspace_context(offset: int = 0, experiment_id: str | None = None,
                               binding: MCPWorkspaceBinding | None = None) -> WorkspaceContext:
        """Read trials and observations. hierarchy.project_distinct_plot_code_count counts physical plots;
        saved_plot_count counts saved records across dates. Pass experiment_id to page one trial."""
        with workspace.lock:
            if binding:
                check_binding(binding)
            return workspace_context(workspace, offset, experiment_id=experiment_id, filter_experiment=True)

    if external:
        server.tool(name="read_workspace_context")(read_professional_workspace_context)

    @external_tool
    @_expected_errors
    def read_experiments(binding: MCPWorkspaceBinding, offset: int = Field(default=0, ge=0)) -> dict:
        """Read a page of saved experiments in display order. Use each id to select its observations."""
        from ..services.ordering import sort_experiments

        with workspace.lock:
            check_binding(binding)
            records = sort_experiments(workspace.list("experiment"))
            page = records[offset:offset + 50]
            return {"items": [{key: row[key] for key in ("id", "name", "code", "updated_at")} for row in page],
                    "total": len(records), "next_offset": offset + 50 if offset + 50 < len(records) else None}

    @server.tool()
    @_expected_errors
    def read_observation(
        observation_id: str,
        binding: MCPWorkspaceBinding,
        offset: int = 0,
    ) -> ObservationSummary:
        """Read saved observation, dataset revisions, bands and CRS; never pixel arrays."""
        with workspace.lock:
            check_binding(binding)
            summary = observation_summary(workspace, observation_id, max(offset, 0))
            if external:
                for dataset in summary.datasets:
                    dataset.bbox = []
            return summary

    @server.tool()
    @_expected_errors
    def submit_preprocessing(
        request: PreprocessRequest,
        binding: MCPWorkspaceBinding,
        operation_key: str,
        observation_revision: str,
        dataset_revisions: dict[str, str],
        plot_revision: int | None = None,
    ) -> JobView:
        """Submit real preprocessing using Classic's service and idempotent intent key."""
        with workspace.lock:
            check_binding(binding)
            digest = payload_hash(
                {
                    "request": request.model_dump(),
                    "observation_revision": observation_revision,
                    "dataset_revisions": dataset_revisions,
                    "plot_revision": plot_revision,
                }
            )
            result = shared_submit_preprocessing(
                workspace,
                jobs,
                access,
                plots,
                request,
                operation_key=check_operation_key(operation_key),
                request_hash=digest,
                observation_revision=observation_revision,
                dataset_revisions=dataset_revisions,
                plot_revision=plot_revision,
            )
            return job_view(result)

    @standard_tool
    @_expected_errors
    def submit_native_job(
        request: NativeExecutionRequest,
        binding: MCPWorkspaceBinding,
        operation_key: str,
    ) -> JobView:
        """Create a managed native Job with an explicit runtime limit and durable logs."""
        with workspace.lock:
            check_binding(binding)
            if request.job_id or request.parent_run_id:
                raise UserError("原生任务归属由任务系统分配", "invalid_job_owner")
            return job_view(
                jobs.submit(
                    "native_exec",
                    "原生执行",
                    request.model_dump(exclude_none=True),
                    operation_key=check_operation_key(operation_key),
                )
            )

    @server.tool()
    @_expected_errors
    def read_job(job_id: str, binding: MCPWorkspaceBinding) -> JobView:
        """Read authoritative persistent Job state and registered result references."""
        with workspace.lock:
            check_binding(binding)
            return job_view(project_job(job_id))

    @server.tool()
    @_expected_errors
    def cancel_job(job_id: str, binding: MCPWorkspaceBinding) -> JobView:
        """Request cancellation; terminal state is returned only after process cleanup."""
        with workspace.lock:
            check_binding(binding)
            if external:
                project_job(job_id)
            return job_view(jobs.cancel(job_id))

    @standard_tool
    @_expected_errors
    def list_artifacts(job_id: str, binding: MCPWorkspaceBinding) -> list[MCPArtifactRef]:
        """Read bounded registered artifact references, hashes and validation status."""
        with workspace.lock:
            check_binding(binding)
            workspace.get("job", job_id)
            return [
                MCPArtifactRef.model_validate(item["data"])
                for item in workspace.list("artifact", job_id)[:100]
                if not is_private_artifact_record(workspace.require(), item)
            ]

    @_expected_errors
    def list_professional_artifacts(job_id: str, binding: MCPWorkspaceBinding) -> list[MCPExternalArtifactRef]:
        """Read bounded registered artifact references, hashes and validation status."""
        with workspace.lock:
            check_binding(binding)
            project_job(job_id)
            return artifact_references(workspace, job_id)

    if external:
        server.tool(name="list_artifacts")(list_professional_artifacts)

    @external_tool
    @_expected_errors
    def read_job_by_operation_key(scope: Literal["project", "modelops"], operation_key: str,
                                  binding: MCPWorkspaceBinding | None = None) -> JobView | None:
        """Resolve an earlier submission in its original scope after a lost reply."""

        target = workspace if scope == "project" else workshop()[0]
        with target.lock:
            if scope == "project":
                if binding is None:
                    raise UserError("查询田间作业需要项目绑定", "workspace_binding_required", 409)
                check_binding(binding)
            job = job_by_operation(target, check_operation_key(operation_key))
            return job_view(job) if job is not None else None

    @external_tool
    @_expected_errors
    def read_phenotype_batch_by_operation_key(operation_key: str, binding: MCPWorkspaceBinding) -> VersionedView | None:
        """Resolve a batch submission and its per-observation Jobs after a lost reply."""
        from ..services.trial_design import stable_id
        from ..services.workflow_results import read_batch

        with workspace.lock:
            check_binding(binding)
            identifier = stable_id("batch", binding.workspace_id, check_operation_key(operation_key))
            try:
                return read_batch(workspace, identifier)
            except UserError as error:
                if error.status == 404:
                    return None
                raise

    @external_tool
    @_expected_errors
    def read_phenotype_algorithms() -> list[AlgorithmView]:
        """Read available measurement methods, band requirements, formulas and units."""
        from ..services.phenotyping import catalog

        return catalog()

    @external_tool
    @_expected_errors
    def read_phenotype_recipes(binding: MCPWorkspaceBinding, offset: int = Field(default=0, ge=0)) -> list[RecipeView]:
        """Read up to 100 saved measurement recipes with versioned parameters."""
        from ..services.phenotyping import list_recipes

        with workspace.lock:
            check_binding(binding)
            return list_recipes(workspace)[offset:offset + 100]

    @external_tool
    @_expected_errors
    def read_trial_workflow(experiment_id: str, binding: MCPWorkspaceBinding) -> dict:
        """List saved batches, result sets, field data and selections for the selected trial."""
        from ..services.workflow_results import trial_workflow

        with workspace.lock:
            check_binding(binding)
            return trial_workflow(workspace, experiment_id)

    @external_tool
    @_expected_errors
    def read_phenotype_result_set(result_set_id: str, binding: MCPWorkspaceBinding) -> dict:
        """Read coverage, source Jobs and frozen observations of one saved result set."""
        from ..services.workflow_results import result_set_summary

        with workspace.lock:
            check_binding(binding)
            return result_set_summary(workspace, result_set_id).model_dump()

    @external_tool
    @_expected_errors
    def read_trial_selection(selection_id: str, binding: MCPWorkspaceBinding, offset: int = 0) -> dict:
        """Read one page of candidate decisions with revisions, criteria and scientific evidence."""
        from ..services.selection import selection_page

        with workspace.lock:
            check_binding(binding)
            return selection_page(workspace, selection_id, offset)

    @external_tool
    @_expected_errors
    def list_phenotype_analyses(binding: MCPWorkspaceBinding, offset: int = Field(default=0, ge=0)) -> dict:
        """List published analysis references for comparison, interpretation or reporting."""
        from ..services.analysis import list_analyses

        with workspace.lock:
            check_binding(binding)
            records = list_analyses(workspace)
            return {"items": [item.model_dump(include={"id", "kind", "title", "job_id", "created_at", "files"})
                              for item in records[offset:offset + 50]],
                    "total": len(records), "next_offset": offset + 50 if offset + 50 < len(records) else None}

    @server.tool()
    @_expected_errors
    def preflight_phenotype_batch(request: BatchRequest, binding: MCPWorkspaceBinding) -> list[ReadinessItem]:
        from ..services.workflow_results import batch_preflight

        with workspace.lock:
            check_binding(binding)
            return batch_preflight(workspace, plots, request)[0]

    @server.tool()
    @_expected_errors
    def submit_phenotype_batch(request: BatchRequest, binding: MCPWorkspaceBinding,
                               operation_key: str) -> VersionedView:
        from ..services.workflow_results import submit_batch

        with workspace.lock:
            check_binding(binding)
            return submit_batch(workspace, jobs, plots, request, key=check_operation_key(operation_key))

    @server.tool()
    @_expected_errors
    def read_phenotype_batch(batch_id: str, binding: MCPWorkspaceBinding) -> VersionedView:
        from ..services.workflow_results import read_batch

        with workspace.lock:
            check_binding(binding)
            return read_batch(workspace, batch_id)

    @server.tool()
    @_expected_errors
    def preflight_phenotype_analysis(request: AnalysisRequest, binding: MCPWorkspaceBinding) -> dict:
        from ..services.analysis import analysis_readiness

        with workspace.lock:
            check_binding(binding)
            return analysis_readiness(workspace, request)

    @server.tool()
    @_expected_errors
    def review_phenotype_measurement(measurement_id: str, request: ReviewRequest,
                                     binding: MCPWorkspaceBinding) -> VersionedView:
        from ..services.workflow_results import save_review

        with workspace.lock:
            check_binding(binding)
            return save_review(workspace, measurement_id, request, "mcp")

    @server.tool()
    @_expected_errors
    def apply_trial_layout(request: LayoutRequest, binding: MCPWorkspaceBinding, commit: bool = False) -> dict:
        """Preview or save an explicit same-trial layout using the returned preview token."""
        from ..services.trial_design import trial_layout

        with workspace.lock:
            check_binding(binding)
            result = trial_layout(workspace, request, commit=commit)
            if commit:
                return {"id": result["id"], "counts": result["data"]["counts"]}
            return {"token": result["token"], "counts": result["counts"],
                    "issues": [row for row in result["links"] if row["state"] != "matched"][:100]}

    @server.tool()
    @_expected_errors
    def import_trial_table(request: TableMapping, binding: MCPWorkspaceBinding,
                           field_observations: bool = False, commit: bool = False) -> dict:
        """Validate column mappings and save a table version with the exact preview token."""
        from ..services.trial_design import map_trial_table

        with workspace.lock:
            check_binding(binding)
            kind = "field_book" if field_observations else "trial_assignment"
            result = map_trial_table(workspace, request, kind, commit=commit)
            if commit:
                return {"id": result["id"], "rows": len(result["data"]["records"])}
            return {"token": result["token"], "blocked": result["blocked"],
                    "issues": [row for row in result["records"] if row["issues"]][:50]}

    @server.tool()
    @_expected_errors
    def save_phenotype_result_set(request: ResultSetRequest, binding: MCPWorkspaceBinding) -> dict:
        from ..services.workflow_results import create_result_set

        with workspace.lock:
            check_binding(binding)
            result = create_result_set(workspace, request)
            return {"id": result["id"], "coverage": result["data"]["coverage"],
                    "overlaps": len(result["data"]["conflicts"])}

    @server.tool()
    @_expected_errors
    def pair_field_observations(request: PairingRequest, binding: MCPWorkspaceBinding) -> dict:
        from ..services.selection import field_pairing

        with workspace.lock:
            check_binding(binding)
            result = field_pairing(workspace, request)
            return {"id": result["id"], **{key: result["data"][key] for key in (
                "n", "bias", "mae", "rmse", "r2", "independent_plots",
            )}, "excluded": len(result["data"]["excluded"])}

    @server.tool()
    @_expected_errors
    def save_trial_selection(request: SelectionRequest, binding: MCPWorkspaceBinding) -> dict:
        from ..services.selection import build_selection

        with workspace.lock:
            check_binding(binding)
            result = build_selection(workspace, request)
            return {"id": result["id"], "entries": len(result["data"]["entries"]),
                    "scope": result["data"]["scope"]}

    @server.tool()
    @_expected_errors
    def decide_trial_selection(selection_id: str, request: DecisionRequest,
                               binding: MCPWorkspaceBinding) -> VersionedView:
        from ..services.selection import save_decision

        with workspace.lock:
            check_binding(binding)
            return save_decision(workspace, selection_id, request, "mcp")

    @server.tool()
    @_expected_errors
    def submit_phenotype_measurement(
        request: MeasurementRequest, binding: MCPWorkspaceBinding, operation_key: str,
        observation_revision: str, dataset_revision: str, plot_revision: int,
    ) -> JobView:
        """Compute actual plot measurements through Classic's versioned service and persistent Jobs."""
        from ..services.phenotyping import submit_measurement

        with workspace.lock:
            check_binding(binding)
            return job_view(submit_measurement(
                workspace, jobs, plots, request,
                operation_key=check_operation_key(operation_key),
                request_hash=payload_hash(request.model_dump() | {
                    "observation_revision": observation_revision,
                    "dataset_revision": dataset_revision, "plot_revision": plot_revision,
                }), observation_revision=observation_revision,
                dataset_revision=dataset_revision, plot_revision=plot_revision,
            ))

    @standard_tool
    @_expected_errors
    def read_measurements(
        observation_id: str, binding: MCPWorkspaceBinding, offset: int = 0,
    ) -> list[MeasurementView]:
        """Read one bounded page of saved plot measurements, QC and evidence. No raster pixels."""
        from ..services.phenotyping import list_measurements

        with workspace.lock:
            check_binding(binding)
            values = list_measurements(workspace, observation_id=observation_id)
            return [MeasurementView.model_validate(row) for row in values[max(offset, 0):max(offset, 0) + 100]]

    if external:
        @server.tool(name="read_measurements")
        @_expected_errors
        def read_measurement_summaries(observation_id: str, binding: MCPWorkspaceBinding,
                                       offset: int = Field(default=0, ge=0),
                                       limit: int = Field(default=20, ge=1, le=100),
                                       trait: str | None = None, job_id: str | None = None) -> list[MCPMeasurementSummary]:
            """Read a page of authoritative plot values, units, method, QC and source Job. Filter by trait or analysis_key."""
            from ..services.phenotyping import list_measurements

            with workspace.lock:
                check_binding(binding)
                values = list_measurements(workspace, observation_id=observation_id, job_id=job_id)
                if trait:
                    values = [row for row in values if trait in (row["trait"], row.get("analysis_key"))]
                return [MCPMeasurementSummary.model_validate(row) for row in values[offset:offset + limit]]

    @server.tool()
    @_expected_errors
    def submit_phenotype_analysis(
        request: AnalysisRequest, binding: MCPWorkspaceBinding, operation_key: str,
    ) -> JobView:
        """Freeze actual measurement inputs and submit statistical analysis as a durable Job."""
        from ..services.analysis import submit_analysis

        with workspace.lock:
            check_binding(binding)
            return job_view(submit_analysis(
                workspace, jobs, request, operation_key=check_operation_key(operation_key),
                request_hash=payload_hash(request.model_dump()),
            ))

    @standard_tool
    @_expected_errors
    def read_phenotype_analysis(analysis_id: str, binding: MCPWorkspaceBinding) -> AnalysisView:
        """Read a published analysis snapshot and result evidence."""
        with workspace.lock:
            check_binding(binding)
            return AnalysisView.model_validate(workspace.get("analysis", analysis_id)["data"])

    if external:
        @server.tool(name="read_phenotype_analysis")
        @_expected_errors
        def read_analysis_summary(analysis_id: str, binding: MCPWorkspaceBinding) -> dict:
            """Read published statistics and up to 50 rows per table. Interpret trends descriptively,
            with sample counts, plot pairing and the preflight compatibility assessment.
            Published files contain the complete evidence."""
            with workspace.lock:
                check_binding(binding)
                analysis = AnalysisView.model_validate(workspace.get("analysis", analysis_id)["data"])
                result = analysis.result.model_dump(exclude_defaults=True)
                totals = {key: len(value) for key, value in result.items() if isinstance(value, list)}
                for key in totals:
                    if key == "series":
                        result.pop(key)
                    else:
                        result[key] = result[key][:50]
                return {"id": analysis.id, "kind": analysis.kind, "title": analysis.title, "job_id": analysis.job_id,
                        "result": result, "row_counts": totals, "measurement_count": len(analysis.measurement_ids),
                        "measurement_job_ids": analysis.measurement_job_ids[:100], "files": analysis.files,
                        "observations": [item.model_dump() for item in analysis.observations[:100]]}

    @server.tool()
    @_expected_errors
    def submit_phenotype_report(
        request: ReportRequest, binding: MCPWorkspaceBinding, operation_key: str,
    ) -> JobView:
        """Generate an evidence-led DOCX and provenance JSON through the shared report Job service."""
        from ..services.analysis import submit_report

        with workspace.lock:
            check_binding(binding)
            return job_view(submit_report(
                workspace, jobs, request, operation_key=check_operation_key(operation_key),
                request_hash=payload_hash(request.model_dump()),
            ))

    @server.tool()
    @_expected_errors
    def read_legacy_model_algorithms(binding: MCPWorkspaceBinding) -> list[LegacyAlgorithmView]:
        """Read project model algorithms, availability, defaults and output kinds, including semantic coverage."""
        from ..services.legacy_models import catalog

        with workspace.lock:
            check_binding(binding)
            return catalog()

    @server.tool()
    @_expected_errors
    def submit_legacy_model_analysis(
        request: LegacyModelRequest, binding: MCPWorkspaceBinding, operation_key: str,
        observation_revision: str, dataset_revision: str, plot_revision: int,
    ) -> JobView:
        """Run project model inference through the shared revision-bound Job service.

        semantic_coverage uses a registered semantic model or an approved default, with optional
        whole_raster and class_raster output.
        """
        from ..services.legacy_models import submit

        with workspace.lock:
            check_binding(binding)
            return job_view(submit(
                workspace, jobs, plots, request, operation_key=check_operation_key(operation_key),
                request_hash=payload_hash(request.model_dump() | {
                    "observation_revision": observation_revision, "dataset_revision": dataset_revision,
                    "plot_revision": plot_revision,
                }), observation_revision=observation_revision, dataset_revision=dataset_revision,
                plot_revision=plot_revision,
            ))

    @server.tool()
    @_expected_errors
    def read_pointcloud_input(dataset_id: str, binding: MCPWorkspaceBinding) -> PointCloudInputView:
        """Read bounded point-cloud metadata, coordinate-unit evidence and source footprint."""
        from ..services.pointcloud import inspect_pointcloud

        with workspace.lock:
            check_binding(binding)
            return inspect_pointcloud(workspace, dataset_id)

    @server.tool()
    @_expected_errors
    def submit_pointcloud_traits(
        request: PointCloudRequest, binding: MCPWorkspaceBinding, operation_key: str,
    ) -> JobView:
        """Extract point-cloud leaf candidates with explicitly declared coordinate units, ROI and evidence."""
        from ..services.pointcloud import submit_pointcloud

        with workspace.lock:
            check_binding(binding)
            return job_view(submit_pointcloud(
                workspace, jobs, request, operation_key=check_operation_key(operation_key),
                request_hash=payload_hash(request.model_dump()),
            ))

    @server.tool()
    @_expected_errors
    def submit_raster_regression(
        request: RasterRegressionRequest, binding: MCPWorkspaceBinding, operation_key: str,
    ) -> JobView:
        """Submit real sample/factor regression, disjoint group validation and windowed COG prediction."""
        from ..services.raster_regression import submit_regression

        with workspace.lock:
            check_binding(binding)
            return job_view(submit_regression(
                workspace, jobs, plots, request, operation_key=check_operation_key(operation_key),
                request_hash=payload_hash(request.model_dump()),
            ))

    @server.tool()
    @_expected_errors
    def read_scientific_result(
        kind: Literal["raster_regression", "pointcloud_result"], identifier: str,
        binding: MCPWorkspaceBinding,
    ) -> dict:
        """Read scientific summary and artifact paths, keeping full point/sample arrays in registered files."""
        with workspace.lock:
            check_binding(binding)
            value = workspace.get(kind, identifier)["data"]
            result = {key: value.get(key) for key in (
                "id", "job_id", "observation_id", "dataset_id", "files", "warnings", "model",
                "train_metrics", "validation_metrics", "sample_count", "excluded_count",
                "prediction_pixel_count", "extrapolation_pixel_count", "leaf_count",
                "average_length_arc_mm", "average_length_straight_mm", "average_width_mm",
                "average_angle_vertical_deg", "coordinate_unit", "unit_source", "scale_to_m",
                "input_sha256", "diagnostics",
            ) if key in value}
            if isinstance(result.get("model"), dict):
                model = dict(result["model"])
                for field in ("training_groups", "training_positions"):
                    if isinstance(model.get(field), list) and len(model[field]) > 20:
                        model[field + "_count"] = len(model[field])
                        model[field] = model[field][:20]
                result["model"] = model
            return result

    @server.tool()
    @_expected_errors
    def list_cv_models(task: str | None = None) -> list[dict]:
        """List bundled and user CV models with task, classes, evaluation summary and defaults."""
        from ..capabilities.cv_model_ops import _library

        return _library(task)

    @server.tool()
    @_expected_errors
    def list_modelling_tasks(include_archived: bool = False) -> list[dict]:
        """List model-workshop modelling tasks (global, independent of the open project)."""
        from ..cv.tasks import list_tasks

        ws, _jobs = workshop()
        return [item.model_dump(exclude={"conversation_ids"}) for item in list_tasks(ws, include_archived)]

    @server.tool()
    @_expected_errors
    def read_modelling_task(task_id: str) -> dict:
        """Read one modelling task with datasets, splits, training runs, candidates and evaluations."""
        from ..cv.views import task_detail

        ws, _jobs = workshop()
        detail = task_detail(ws, task_id)
        if not external:
            return detail.model_dump()
        return detail.model_dump(exclude={
            "task": {"conversation_ids", "origin"},
            "datasets": {"__all__": {"data": {"source_path"}}},
            "snapshots": {"__all__": {"data": {"group_keys"}}},
            "evaluations": {"__all__": {"data": {"per_group", "failures"}}},
        })

    @server.tool()
    @_expected_errors
    def read_cv_dataset_overview(
        dataset_id: str, limit: int = Field(default=MAX_OVERVIEW_SAMPLES, ge=1, le=MAX_OVERVIEW_SAMPLES),
    ) -> DatasetOverview:
        """Inspect bounded sample metadata across a workshop dataset's source splits and groups."""

        ws, _jobs = workshop()
        return dataset_overview(ws, dataset_id, limit)

    @server.tool()
    @_expected_errors
    def cv_runtime_status() -> dict:
        """Report the separately installed cv-train runtime (torch, CUDA, devices)."""
        from ..cv.runtime import status

        return status().model_dump(exclude={"path", "interpreter"} if external else set())

    @server.tool()
    @_expected_errors
    def read_cv_annotation_spec(task_id: str) -> AnnotationSpecView | None:
        """Read the model workshop task's annotation requirements."""
        from ..cv import annotations

        return annotations.read_spec(workshop()[0], task_id)

    @server.tool()
    @_expected_errors
    def save_cv_annotation_spec(task_id: str, request: AnnotationSpec) -> AnnotationSpecView:
        """Save the task's classes, geometry, counts, tile size and GSD."""
        from ..cv import annotations

        return annotations.put_spec(workshop()[0], task_id, request)

    @server.tool()
    @_expected_errors
    def sample_cv_annotation_images(dataset_id: str, request: SamplingRequest) -> AnnotationSampleList:
        """Sample frozen images across dataset groups."""
        from ..cv import annotations

        return annotations.sample(workshop()[0], dataset_id, request)

    @server.tool()
    @_expected_errors
    def read_cv_annotation_history(dataset_id: str) -> AnnotationHistory:
        """Read immutable annotation revision lineage."""
        from ..cv import annotations

        return annotations.history(workshop()[0], dataset_id)

    @server.tool()
    @_expected_errors
    def read_cv_annotation_diff(dataset_id: str, revision: int, offset: int = 0, limit: int = 25) -> AnnotationDiff:
        """Read revision totals and a bounded page of changed objects compared with the parent."""
        from ..cv import annotations

        return annotations.diff(workshop()[0], dataset_id, revision, max(0, offset), max(0, min(limit, 100)))

    @server.tool()
    @_expected_errors
    def read_cv_annotation_queue(dataset_id: str, revision: int | None = None,
                                 offset: int = 0, limit: int = 50) -> AnnotationQueue:
        """Read a bounded page of flagged items from a revision."""
        from ..cv import annotations

        return annotations.queue(workshop()[0], dataset_id, revision, max(0, offset), max(1, min(limit, 100)))

    @server.tool()
    @_expected_errors
    def run_cv_annotation_checks(dataset_id: str, request: AnnotationCheckRequest, operation_key: str) -> JobView:
        """Queue annotation geometry and candidate disagreement checks."""
        from ..cv import annotation_jobs

        ws, model_jobs = workshop()
        return job_view(annotation_jobs.submit_checks(
            ws, model_jobs, dataset_id, request, operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def accept_cv_annotation_revision(dataset_id: str, revision: int) -> AnnotationHistory:
        """Select an already-reviewed dataset revision for snapshotting."""
        from ..cv import annotations

        return annotations.accept_revision(workshop()[0], dataset_id, revision)

    @server.tool()
    @_expected_errors
    def check_sam3_access() -> dict[str, str]:
        """Check the gated SAM 3 weight access. Download and GPU use require in-app approval."""
        from ..cv import annotation_jobs
        from ..cv.registry import settings

        annotation_jobs.sam_access(settings())
        return {"state": "authorized"}

    @server.tool()
    @_expected_errors
    def create_modelling_task(request: CvTaskCreate) -> CvTaskView:
        """Create a global model-workshop task from an explicit target, classes and applicability."""
        from ..cv.tasks import create_task

        ws, _jobs = workshop()
        return create_task(ws, request)

    @server.tool()
    @_expected_errors
    def list_cv_project_source(path: str) -> dict:
        """Inspect observations, RGB rasters and label sources in a granted project directory."""
        from ..cv.project_source import catalog

        access.selected_source(path)
        return catalog(Path(path)).model_dump()

    def inspect_cv_dataset_source_request(request: DatasetInspectRequest) -> dict:
        """Inspect a granted local dataset, a project selection or a Hugging Face dataset revision."""
        from ..cv import service

        if request.path:
            access.selected_source(request.path)
        ws, _jobs = workshop()
        return service.inspect_source(ws, request).model_dump()

    if external:
        def inspect_cv_dataset_source(request: DatasetInspectRequest) -> dict:
            return inspect_cv_dataset_source_request(request)
    else:
        def inspect_cv_dataset_source(request: dict) -> dict:
            return inspect_cv_dataset_source_request(DatasetInspectRequest.model_validate(request))

    server.tool(description=inspect_cv_dataset_source_request.__doc__)(_expected_errors(inspect_cv_dataset_source))

    def import_cv_dataset_request(request: DatasetImportRequest, operation_key: str) -> JobView:
        """Import a preflighted local, project or Hugging Face dataset in a global workshop Job."""
        from ..cv import service

        if request.path:
            access.selected_source(request.path)
        ws, model_jobs = workshop()
        return job_view(service.submit_import(
            ws, model_jobs, request, operation_key=check_operation_key(operation_key)))

    if external:
        def import_cv_dataset(request: DatasetImportRequest, operation_key: str) -> JobView:
            return import_cv_dataset_request(request, operation_key)
    else:
        def import_cv_dataset(request: dict, operation_key: str) -> JobView:
            return import_cv_dataset_request(DatasetImportRequest.model_validate(request), operation_key)

    server.tool(description=import_cv_dataset_request.__doc__)(_expected_errors(import_cv_dataset))

    def create_cv_snapshot_request(request: SnapshotRequest) -> dict:
        """Freeze one imported dataset and annotation revision as an immutable snapshot."""
        from ..cv import service

        ws, _jobs = workshop()
        return service.create_snapshot(ws, request)

    if external:
        def create_cv_snapshot(request: SnapshotRequest) -> dict:
            return create_cv_snapshot_request(request)
    else:
        def create_cv_snapshot(request: dict) -> dict:
            return create_cv_snapshot_request(SnapshotRequest.model_validate(request))

    server.tool(description=create_cv_snapshot_request.__doc__)(_expected_errors(create_cv_snapshot))

    def create_cv_split_request(request: SplitRequest) -> dict:
        """Create a leakage-safe grouped train, validation and locked-test split."""
        from ..cv import service

        ws, _jobs = workshop()
        return service.create_split(ws, request)

    if external:
        def create_cv_split(request: SplitRequest) -> dict:
            return create_cv_split_request(request)
    else:
        def create_cv_split(request: dict) -> dict:
            return create_cv_split_request(SplitRequest.model_validate(request))

    server.tool(description=create_cv_split_request.__doc__)(_expected_errors(create_cv_split))

    def submit_cv_training_request(request: TrainingRequest, operation_key: str) -> JobView:
        """Submit YOLO26, SegFormer or frozen DINOv3 head training in the cv-train runtime."""
        from ..cv import service

        ws, model_jobs = workshop()
        return job_view(service.submit_training(
            ws, model_jobs, request,
            operation_key=check_operation_key(operation_key)))

    if external:
        def submit_cv_training(request: TrainingRequest, operation_key: str) -> JobView:
            return submit_cv_training_request(request, operation_key)
    else:
        def submit_cv_training(request: dict, operation_key: str) -> JobView:
            return submit_cv_training_request(TrainingRequest.model_validate(request), operation_key)

    server.tool(description=submit_cv_training_request.__doc__)(_expected_errors(submit_cv_training))

    @external_tool
    @_expected_errors
    def read_cv_job(job_id: str) -> JobView:
        """Read a persistent model workshop Job by id, independently of the open field project."""
        ws, _jobs = workshop()
        return job_view(workshop_job(ws, job_id))

    @external_tool
    @_expected_errors
    def list_cv_artifacts(job_id: str) -> list[MCPExternalArtifactRef]:
        """Read registered workshop result files, hashes and validation status for one Job."""
        ws, _jobs = workshop()
        with ws.lock:
            workshop_job(ws, job_id)
            return artifact_references(ws, job_id)

    @external_tool
    @_expected_errors
    def cancel_cv_job(job_id: str) -> JobView:
        """Cancel a workshop Job. For training, wait for a persisted checkpoint before requesting cancellation."""
        ws, model_jobs = workshop()
        with ws.lock:
            workshop_job(ws, job_id)
            return job_view(model_jobs.cancel(job_id))

    @external_tool
    @_expected_errors
    def read_training_metrics(training_run_id: str, last: int = Field(default=20, ge=1, le=300)) -> list[dict]:
        """Read the latest per-epoch validation metrics for one workshop training run."""
        from ..cv.views import training_metrics

        ws, _jobs = workshop()
        return training_metrics(ws, training_run_id)[-last:]

    @external_tool
    @_expected_errors
    def resume_cv_training(request: ResumeRequest, operation_key: str) -> JobView:
        """Resume an interrupted workshop run from its persisted checkpoint and original split."""
        from ..cv import service

        ws, model_jobs = workshop()
        with ws.lock:
            return job_view(service.submit_resume(ws, model_jobs, request,
                                                        operation_key=check_operation_key(operation_key)))

    @external_tool
    @_expected_errors
    def read_cv_evaluation(evaluation_id: str) -> dict:
        """Read the independent test metrics, count errors, ONNX parity and report reference."""
        from ..cv.views import evaluation_summary

        ws, _jobs = workshop()
        return evaluation_summary(ws.get("cv_evaluation", evaluation_id)).model_dump()

    @server.tool()
    @_expected_errors
    def extract_cv_features(request: FeatureRequest, operation_key: str) -> JobView:
        """Cache DINOv3 features for train/val. May download gated Hub weights."""
        from ..cv.embeddings import submit_features

        ws, model_jobs = workshop()
        return job_view(submit_features(ws, model_jobs, request,
                                             operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def check_cv_applicability(request: ApplicabilityRequest, operation_key: str) -> JobView:
        """Compare local artifacts on a labelled dataset/snapshot or a granted unlabelled directory."""
        from ..cv.applicability import submit_check

        if request.directory:
            access.selected_source(request.directory)
        ws, model_jobs = workshop()
        return job_view(submit_check(ws, model_jobs, request, operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def read_cv_applicability(check_id: str) -> dict:
        """Read one finished applicability verdict and its evidence."""
        from ..cv.applicability import ApplicabilityReport

        ws, _jobs = workshop()
        data = ws.get("cv_applicability", check_id)["data"]
        return ApplicabilityReport.model_validate(data).model_dump(exclude_none=True)

    def submit_cv_evaluation_request(request: EvaluationRequest, operation_key: str) -> JobView:
        """Evaluate a candidate on its locked test set and run ONNX application parity."""
        from ..cv import service

        ws, model_jobs = workshop()
        return job_view(service.submit_evaluation(
            ws, model_jobs, request,
            operation_key=check_operation_key(operation_key)))

    if external:
        def submit_cv_evaluation(request: EvaluationRequest, operation_key: str) -> JobView:
            return submit_cv_evaluation_request(request, operation_key)
    else:
        def submit_cv_evaluation(request: dict, operation_key: str) -> JobView:
            return submit_cv_evaluation_request(EvaluationRequest.model_validate(request), operation_key)

    server.tool(description=submit_cv_evaluation_request.__doc__)(_expected_errors(submit_cv_evaluation))

    def register_cv_model_request(request: RegisterRequest) -> dict:
        """Register an independently evaluated, parity-passed candidate without changing defaults."""
        from ..cv import service

        ws, _jobs = workshop()
        return service.register_candidate(ws, request).model_dump()

    if external:
        def register_cv_model(request: RegisterRequest) -> dict:
            return register_cv_model_request(request)
    else:
        def register_cv_model(request: dict) -> dict:
            return register_cv_model_request(RegisterRequest.model_validate(request))

    server.tool(description=register_cv_model_request.__doc__)(_expected_errors(register_cv_model))

    @standard_tool
    @_expected_errors
    def delete_cv_model(request: dict) -> dict:
        """Delete a user-library model version; requires request["confirm"] to be true."""
        from ..core import UserError
        from ..cv import service
        from ..cv.schemas import DeleteModelRequest

        payload = dict(request)
        if payload.pop("confirm", None) is not True:
            raise UserError("删除模型库版本需要 confirm=true", "confirm_required")
        ws, _jobs = workshop()
        body = DeleteModelRequest.model_validate(payload)
        return service.delete_model(ws, body.model_id, body.reason)

    return server
