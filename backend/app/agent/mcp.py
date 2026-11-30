"""MCP transports project the existing local services; no extra workspace is opened."""

from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset

from ..analysis.schemas import AnalysisRequest, AnalysisView, ReportRequest
from ..capabilities.compute import agent_job_view
from ..capabilities.context import ObservationRef, WorkspaceContext
from ..core import Access, UserError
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
from ..cv.tasks import CvTaskCreate, CvTaskView
from ..db import Workspace
from ..jobs import Jobs
from ..legacy_models.schemas import LegacyAlgorithmView, LegacyModelRequest
from ..phenotyping.schemas import MeasurementRequest, MeasurementView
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
from .native import NativeExecutionRequest, native_environment
from .private_paths import is_private_artifact_record
from .repository import payload_hash


class MCPConnection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,48}$")
    enabled: bool = False
    transport: Literal["streamable_http", "stdio"] = "streamable_http"
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    credential_ref: str | None = Field(default=None, pattern=r"^YZPT_MCP_[A-Z0-9_]*(KEY|TOKEN)$")
    timeout_seconds: float = Field(default=30, ge=1, le=120)

    @model_validator(mode="after")
    def validate_transport(self) -> MCPConnection:
        if self.transport == "streamable_http":
            if not self.url:
                raise ValueError("缺少 MCP 服务地址")
            parsed = urlsplit(self.url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("MCP 服务地址无效")
            if parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("MCP 地址不能包含凭据或查询参数")
            if self.command or self.args or self.cwd:
                raise ValueError("HTTP 连接不能包含原生命令")
        else:
            if not self.command or not Path(self.command).is_absolute():
                raise ValueError("MCP 原生命令须使用绝对路径")
            if Path(self.command).suffix.lower() in {".cmd", ".bat"}:
                raise ValueError("MCP 原生命令须使用可执行文件")
            if self.url:
                raise ValueError("stdio 连接不能包含服务地址")
            if self.cwd and not Path(self.cwd).is_absolute():
                raise ValueError("MCP 工作目录须使用绝对路径")
        return self


def mcp_client_toolsets(connections: list[MCPConnection]) -> list[AbstractToolset]:
    """Only explicit enabled connections enter Pydantic's own tool lifecycle."""
    from fastmcp.client.transports import StdioTransport

    if len({connection.id for connection in connections}) != len(connections):
        raise UserError("MCP 连接名称重复", "mcp_duplicate_connection")
    result = []
    for connection in connections:
        if not connection.enabled:
            continue
        credential = os.getenv(connection.credential_ref) if connection.credential_ref else None
        if connection.credential_ref and not credential:
            raise UserError(f"MCP 连接缺少凭据：{connection.id}", "mcp_credential_missing")
        options = {
            "id": "external-mcp-" + connection.id,
            "init_timeout": connection.timeout_seconds,
            "read_timeout": connection.timeout_seconds,
            "tool_error_behavior": "failed",
            "include_instructions": False,
        }
        if connection.transport == "streamable_http":
            toolset = MCPToolset(
                connection.url,
                headers={"Authorization": "Bearer " + credential} if credential else {},
                **options,
            )
        else:
            command = Path(connection.command or "")
            if not command.is_file() or (connection.cwd and not Path(connection.cwd).is_dir()):
                raise UserError(f"MCP 原生环境不可用：{connection.id}", "mcp_environment_missing")
            environment = native_environment()
            if credential:
                environment["MCP_AUTH_TOKEN"] = credential
            transport = StdioTransport(
                command=str(command),
                args=connection.args,
                cwd=connection.cwd,
                env=environment,
                keep_alive=False,
            )
            toolset = MCPToolset(transport, **options)
        result.append(toolset.prefixed("mcp_" + connection.id))
    return result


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


class MCPWorkspaceBinding(BaseModel):
    workspace_id: str
    workspace_epoch: str


class MCPArtifactRef(BaseModel):
    id: str
    job_id: str
    run_id: str | None = None
    path_rel: str | None = None
    sha256: str
    size_bytes: int
    validation_state: str
    storage: str


def create_mcp_server(
    workspace: Workspace,
    jobs: Jobs,
    access: Access,
    plots: Plots,
) -> MCPServer:
    server = MCPServer(
        "yzpt-next",
        version="0.3.0",
        title="育种表型领域能力",
        instructions="Use saved object revisions and persistent Job references. "
        "Metadata is bounded; raster pixels remain local. Tools share Classic services.",
    )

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
        return "mcp:" + key

    @server.tool()
    @_expected_errors
    def discover_capabilities() -> list[dict]:
        """Discover implemented capabilities exposed by this domain MCP adapter."""
        from ..capabilities.compute import capability_catalog

        exposed = {"read_observation", "submit_preprocessing", "submit_native_job",
                   "phenotyping", "phenotype_analysis", "science_extensions"}
        return [item.model_dump() for item in capability_catalog() if item.capability_id in exposed]

    @server.tool()
    @_expected_errors
    def read_workspace_binding() -> MCPWorkspaceBinding:
        """Read persistent workspace identity and the current open-lifecycle epoch."""
        return MCPWorkspaceBinding.model_validate(workspace.binding())

    @server.tool()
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
            return observation_summary(workspace, observation_id, max(offset, 0))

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
            return agent_job_view(result)

    @server.tool()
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
            return agent_job_view(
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
            return agent_job_view(workspace.get("job", job_id)["data"])

    @server.tool()
    @_expected_errors
    def cancel_job(job_id: str, binding: MCPWorkspaceBinding) -> JobView:
        """Request cancellation; terminal state is returned only after process cleanup."""
        with workspace.lock:
            check_binding(binding)
            return agent_job_view(jobs.cancel(job_id))

    @server.tool()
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
            return agent_job_view(submit_measurement(
                workspace, jobs, plots, request,
                operation_key=check_operation_key(operation_key),
                request_hash=payload_hash(request.model_dump() | {
                    "observation_revision": observation_revision,
                    "dataset_revision": dataset_revision, "plot_revision": plot_revision,
                }), observation_revision=observation_revision,
                dataset_revision=dataset_revision, plot_revision=plot_revision,
            ))

    @server.tool()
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

    @server.tool()
    @_expected_errors
    def submit_phenotype_analysis(
        request: AnalysisRequest, binding: MCPWorkspaceBinding, operation_key: str,
    ) -> JobView:
        """Freeze actual measurement inputs and submit statistical analysis as a durable Job."""
        from ..services.analysis import submit_analysis

        with workspace.lock:
            check_binding(binding)
            return agent_job_view(submit_analysis(
                workspace, jobs, request, operation_key=check_operation_key(operation_key),
                request_hash=payload_hash(request.model_dump()),
            ))

    @server.tool()
    @_expected_errors
    def read_phenotype_analysis(analysis_id: str, binding: MCPWorkspaceBinding) -> AnalysisView:
        """Read a published analysis snapshot and result evidence."""
        with workspace.lock:
            check_binding(binding)
            return AnalysisView.model_validate(workspace.get("analysis", analysis_id)["data"])

    @server.tool()
    @_expected_errors
    def submit_phenotype_report(
        request: ReportRequest, binding: MCPWorkspaceBinding, operation_key: str,
    ) -> JobView:
        """Generate an evidence-led DOCX and provenance JSON through the shared report Job service."""
        from ..services.analysis import submit_report

        with workspace.lock:
            check_binding(binding)
            return agent_job_view(submit_report(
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
            return agent_job_view(submit(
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
            return agent_job_view(submit_pointcloud(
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
            return agent_job_view(submit_regression(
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
        from ..cv.registry import workshop
        from ..cv.tasks import list_tasks

        ws, _jobs = workshop()
        return [item.model_dump(exclude={"conversation_ids"}) for item in list_tasks(ws, include_archived)]

    @server.tool()
    @_expected_errors
    def read_modelling_task(task_id: str) -> dict:
        """Read one modelling task with datasets, splits, training runs, candidates and evaluations."""
        from ..cv.registry import workshop
        from ..cv.views import task_detail

        ws, _jobs = workshop()
        return task_detail(ws, task_id).model_dump()

    @server.tool()
    @_expected_errors
    def read_cv_dataset_overview(
        dataset_id: str, limit: int = Field(default=MAX_OVERVIEW_SAMPLES, ge=1, le=MAX_OVERVIEW_SAMPLES),
    ) -> DatasetOverview:
        """Inspect bounded sample metadata across a workshop dataset's source splits and groups."""
        from ..cv.registry import workshop

        ws, _jobs = workshop()
        return dataset_overview(ws, dataset_id, limit)

    @server.tool()
    @_expected_errors
    def cv_runtime_status() -> dict:
        """Report the separately installed cv-train runtime (torch, CUDA, devices)."""
        from ..cv.runtime import status

        return status().model_dump()

    @server.tool()
    @_expected_errors
    def read_cv_annotation_spec(task_id: str) -> AnnotationSpecView | None:
        """Read the model workshop task's annotation requirements."""
        from ..cv import annotations
        from ..cv.registry import workshop

        return annotations.read_spec(workshop()[0], task_id)

    @server.tool()
    @_expected_errors
    def save_cv_annotation_spec(task_id: str, request: AnnotationSpec) -> AnnotationSpecView:
        """Save the task's classes, geometry, counts, tile size and GSD."""
        from ..cv import annotations
        from ..cv.registry import workshop

        return annotations.put_spec(workshop()[0], task_id, request)

    @server.tool()
    @_expected_errors
    def sample_cv_annotation_images(dataset_id: str, request: SamplingRequest) -> AnnotationSampleList:
        """Sample frozen images across dataset groups."""
        from ..cv import annotations
        from ..cv.registry import workshop

        return annotations.sample(workshop()[0], dataset_id, request)

    @server.tool()
    @_expected_errors
    def read_cv_annotation_history(dataset_id: str) -> AnnotationHistory:
        """Read immutable annotation revision lineage."""
        from ..cv import annotations
        from ..cv.registry import workshop

        return annotations.history(workshop()[0], dataset_id)

    @server.tool()
    @_expected_errors
    def read_cv_annotation_diff(dataset_id: str, revision: int, offset: int = 0, limit: int = 25) -> AnnotationDiff:
        """Read revision totals and a bounded page of changed objects compared with the parent."""
        from ..cv import annotations
        from ..cv.registry import workshop

        return annotations.diff(workshop()[0], dataset_id, revision, max(0, offset), max(0, min(limit, 100)))

    @server.tool()
    @_expected_errors
    def read_cv_annotation_queue(dataset_id: str, revision: int | None = None,
                                 offset: int = 0, limit: int = 50) -> AnnotationQueue:
        """Read a bounded page of flagged items from a revision."""
        from ..cv import annotations
        from ..cv.registry import workshop

        return annotations.queue(workshop()[0], dataset_id, revision, max(0, offset), max(1, min(limit, 100)))

    @server.tool()
    @_expected_errors
    def run_cv_annotation_checks(dataset_id: str, request: AnnotationCheckRequest, operation_key: str) -> JobView:
        """Queue annotation geometry and candidate disagreement checks."""
        from ..cv import annotation_jobs
        from ..cv.registry import workshop

        ws, model_jobs = workshop()
        return agent_job_view(annotation_jobs.submit_checks(
            ws, model_jobs, dataset_id, request, operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def accept_cv_annotation_revision(dataset_id: str, revision: int) -> AnnotationHistory:
        """Select an already-reviewed dataset revision for snapshotting."""
        from ..cv import annotations
        from ..cv.registry import workshop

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
        from ..cv.registry import workshop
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

    @server.tool()
    @_expected_errors
    def inspect_cv_dataset_source(request: dict) -> dict:
        """Inspect a granted local dataset, a project selection or a Hugging Face dataset revision."""
        from ..cv import service
        from ..cv.registry import workshop
        from ..cv.schemas import DatasetInspectRequest

        body = DatasetInspectRequest.model_validate(request)
        if body.path:
            access.selected_source(body.path)
        ws, _jobs = workshop()
        return service.inspect_source(ws, body).model_dump()

    @server.tool()
    @_expected_errors
    def import_cv_dataset(request: dict, operation_key: str) -> JobView:
        """Import a preflighted local, project or Hugging Face dataset in a global workshop Job."""
        from ..cv import service
        from ..cv.registry import workshop
        from ..cv.schemas import DatasetImportRequest

        body = DatasetImportRequest.model_validate(request)
        if body.path:
            access.selected_source(body.path)
        ws, model_jobs = workshop()
        return agent_job_view(service.submit_import(
            ws, model_jobs, body, operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def create_cv_snapshot(request: dict) -> dict:
        """Freeze one imported dataset and annotation revision as an immutable snapshot."""
        from ..cv import service
        from ..cv.registry import workshop
        from ..cv.schemas import SnapshotRequest

        ws, _jobs = workshop()
        return service.create_snapshot(ws, SnapshotRequest.model_validate(request))

    @server.tool()
    @_expected_errors
    def create_cv_split(request: dict) -> dict:
        """Create a leakage-safe grouped train, validation and locked-test split."""
        from ..cv import service
        from ..cv.registry import workshop
        from ..cv.schemas import SplitRequest

        ws, _jobs = workshop()
        return service.create_split(ws, SplitRequest.model_validate(request))

    @server.tool()
    @_expected_errors
    def submit_cv_training(request: dict, operation_key: str) -> JobView:
        """Submit YOLO26, SegFormer or frozen DINOv3 head training in the cv-train runtime."""
        from ..cv import service
        from ..cv.registry import workshop
        from ..cv.schemas import TrainingRequest

        ws, model_jobs = workshop()
        return agent_job_view(service.submit_training(
            ws, model_jobs, TrainingRequest.model_validate(request),
            operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def extract_cv_features(request: FeatureRequest, operation_key: str) -> JobView:
        """Cache DINOv3 features for train/val. May download gated Hub weights."""
        from ..cv.embeddings import submit_features
        from ..cv.registry import workshop

        ws, model_jobs = workshop()
        return agent_job_view(submit_features(ws, model_jobs, request,
                                             operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def check_cv_applicability(request: ApplicabilityRequest, operation_key: str) -> JobView:
        """Compare local artifacts on a labelled dataset/snapshot or a granted unlabelled directory."""
        from ..cv.applicability import submit_check
        from ..cv.registry import workshop

        if request.directory:
            access.selected_source(request.directory)
        ws, model_jobs = workshop()
        return agent_job_view(submit_check(ws, model_jobs, request, operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def read_cv_applicability(check_id: str) -> dict:
        """Read one finished applicability verdict and its evidence."""
        from ..cv.applicability import ApplicabilityReport
        from ..cv.registry import workshop

        ws, _jobs = workshop()
        data = ws.get("cv_applicability", check_id)["data"]
        return ApplicabilityReport.model_validate(data).model_dump(exclude_none=True)

    @server.tool()
    @_expected_errors
    def submit_cv_evaluation(request: dict, operation_key: str) -> JobView:
        """Evaluate a candidate on its locked test set and run ONNX application parity."""
        from ..cv import service
        from ..cv.registry import workshop
        from ..cv.schemas import EvaluationRequest

        ws, model_jobs = workshop()
        return agent_job_view(service.submit_evaluation(
            ws, model_jobs, EvaluationRequest.model_validate(request),
            operation_key=check_operation_key(operation_key)))

    @server.tool()
    @_expected_errors
    def register_cv_model(request: dict) -> dict:
        """Register an independently evaluated, parity-passed candidate without changing defaults."""
        from ..cv import service
        from ..cv.registry import workshop
        from ..cv.schemas import RegisterRequest

        ws, _jobs = workshop()
        return service.register_candidate(ws, RegisterRequest.model_validate(request)).model_dump()

    @server.tool()
    @_expected_errors
    def delete_cv_model(request: dict) -> dict:
        """Delete a user-library model version; requires request["confirm"] to be true."""
        from ..core import UserError
        from ..cv import service
        from ..cv.registry import workshop
        from ..cv.schemas import DeleteModelRequest

        payload = dict(request)
        if payload.pop("confirm", None) is not True:
            raise UserError("删除模型库版本需要 confirm=true", "confirm_required")
        ws, _jobs = workshop()
        body = DeleteModelRequest.model_validate(payload)
        return service.delete_model(ws, body.model_id, body.reason)

    return server
