"""Typed access to migrated models, point clouds and sample-to-raster regression."""

from __future__ import annotations

from typing import Literal

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..core import UserError
from ..legacy_models.schemas import LegacyAlgorithmView, LegacyModelRequest
from ..pointcloud.schemas import PointCloudInputView, PointCloudRequest
from ..raster_regression.schemas import RasterRegressionRequest
from ..schemas import JobView
from .context import AgentDependencies
from .phenotyping import _scope, _submit


def science_extension_tools(*, read_only: bool = False) -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def read_legacy_model_algorithms(
        ctx: RunContext[AgentDependencies],
    ) -> list[LegacyAlgorithmView]:
        """Read project model algorithms, availability, defaults and output kinds, including semantic coverage."""
        from ..services.legacy_models import catalog

        ctx.deps.check_binding()
        return catalog()

    @tools.tool
    def read_pointcloud_input(
        ctx: RunContext[AgentDependencies], dataset_id: str,
    ) -> PointCloudInputView:
        """Read bounded point-cloud header/sample metadata and unit evidence; never load all points into context."""
        from ..services.pointcloud import inspect_pointcloud

        deps = ctx.deps
        deps.check_binding()
        dataset = deps.workspace.get("dataset", dataset_id)
        _scope(deps, [dataset["parent_id"]])
        return inspect_pointcloud(deps.workspace, dataset_id)

    @tools.tool
    def read_scientific_results(
        ctx: RunContext[AgentDependencies],
        kind: Literal["raster_regression", "pointcloud_result"], identifier: str | None = None,
        offset: int = 0,
    ) -> dict:
        """Read saved scientific results and evidence. Long sample/leaf arrays remain in files; this returns bounded pages."""
        deps = ctx.deps
        deps.check_binding()
        if not identifier:
            values = deps.workspace.list(kind)
            scoped = []
            for row in values:
                value = row["data"]
                try:
                    if value.get("observation_id"):
                        _scope(deps, [value["observation_id"]])
                except UserError:
                    continue
                scoped.append({key: value.get(key) for key in (
                    "id", "job_id", "observation_id", "title", "created_at", "files",
                    "train_metrics", "validation_metrics", "warnings", "qc",
                )})
            start = max(offset, 0)
            return {"items": scoped[start:start + 50], "total": len(scoped),
                    "next_offset": start + 50 if start + 50 < len(scoped) else None}
        value = dict(deps.workspace.get(kind, identifier)["data"])
        if value.get("observation_id"):
            _scope(deps, [value["observation_id"]])
        omitted = {}
        for key in ("points", "leaves", "leaf_candidates", "paths"):
            if isinstance(value.get(key), list) and len(value[key]) > 50:
                omitted[key] = len(value[key])
                start = max(offset, 0)
                value[key] = value[key][start:start + 50]
        for key in ("input_snapshot", "sample_snapshot", "plot_snapshot"):
            if key in value:
                value.pop(key)
                omitted[key] = "registered evidence files"
        if isinstance(value.get("leaves"), list):
            leaves = []
            for leaf in value["leaves"]:
                bounded = dict(leaf)
                for field in ("path", "width_samples"):
                    if isinstance(bounded.get(field), list) and len(bounded[field]) > 20:
                        bounded[field + "_count"] = len(bounded[field])
                        bounded[field] = bounded[field][:20]
                leaves.append(bounded)
            value["leaves"] = leaves
        if isinstance(value.get("model"), dict):
            model = dict(value["model"])
            for field in ("training_groups", "training_positions"):
                if isinstance(model.get(field), list) and len(model[field]) > 20:
                    model[field + "_count"] = len(model[field])
                    model[field] = model[field][:20]
            value["model"] = model
        return value | {"bounded_fields": omitted}

    if read_only:
        return tools

    @tools.tool
    async def submit_legacy_model_analysis(
        ctx: RunContext[AgentDependencies], request: LegacyModelRequest,
    ) -> JobView:
        """Run project RGB model inference or the explicit legacy lodging heuristic as a persistent Job.

        For semantic_coverage, supply a registered semantic model or use task:semantic_segmentation's
        approved default. Select saved plots or whole_raster and optionally publish class_raster.
        Never call disease/insect detections severity grades, or growth-stage classes numeric leaf age.
        Call await_jobs for the result, then read actual measurement value_text/probabilities, QC and evidence.
        """
        from ..services.legacy_models import submit

        deps = ctx.deps
        try:
            _scope(deps, [request.observation_id])
            if deps.observation_id and deps.observation_id != request.observation_id:
                raise UserError("模型解析须使用任务绑定的观测", "observation_binding_mismatch", 409)
            context = deps.context or {}
            source = next((row for row in context.get("datasets", [])
                           if row["id"] == request.dataset_id), None)
            return await _submit(ctx, request, lambda **options: submit(
                deps.workspace, deps.jobs, deps.plots, request,
                observation_revision=context.get("revision"),
                dataset_revision=source.get("revision") if source else None,
                plot_revision=context.get("plot_revision"), **options,
            ), identity="legacy_models")
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    async def submit_raster_regression(
        ctx: RunContext[AgentDependencies], request: RasterRegressionRequest,
    ) -> JobView:
        """Fit or reuse a sample-to-raster model with actual factors, CRS sampling, grouped holdout and windowed COG prediction.

        State the response meaning/unit. Never infer LAI/yield calibration from RGB proxies.
        Training metrics differ from held-out validation. Preserve missing pixels, group separation,
        feature semantics, extrapolation warnings, model/input hashes and residual evidence.
        """
        from ..services.raster_regression import submit_regression

        deps = ctx.deps
        try:
            _scope(deps, [request.observation_id])
            if deps.observation_id and deps.observation_id != request.observation_id:
                raise UserError("栅格回归须使用任务绑定的观测", "observation_binding_mismatch", 409)
            return await _submit(ctx, request, lambda **options: submit_regression(
                deps.workspace, deps.jobs, deps.plots, request, **options,
            ), identity="raster_regression")
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    async def submit_pointcloud_traits(
        ctx: RunContext[AgentDependencies], request: PointCloudRequest,
    ) -> JobView:
        """Extract real point-cloud leaf candidates through a persistent Job with explicit units and ROI.

        Confirm coordinate_unit and unit_source from metadata or the user. Field LAS density may
        not resolve individual leaves. Missing/disconnected data must not become zero traits.
        Read path evidence, count/length/width/inclination QC and scientific limitations.
        """
        from ..services.pointcloud import submit_pointcloud

        deps = ctx.deps
        try:
            _scope(deps, [request.observation_id])
            if deps.observation_id and deps.observation_id != request.observation_id:
                raise UserError("点云计算须使用任务绑定的观测", "observation_binding_mismatch", 409)
            return await _submit(ctx, request, lambda **options: submit_pointcloud(
                deps.workspace, deps.jobs, request, **options,
            ), identity="pointcloud_traits")
        except UserError as error:
            raise ModelRetry(error.title) from error

    return tools
