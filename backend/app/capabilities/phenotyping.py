"""Scientific tools share the same services, revisions and Jobs as Classic."""

from __future__ import annotations

from pydantic import BaseModel
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.step_persistence import annotate_tool_effect

from ..agent.repository import payload_hash
from ..analysis.schemas import AnalysisRequest, ReportRequest
from ..core import UserError
from ..phenotyping.schemas import (
    AlgorithmView,
    MeasurementRequest,
    MeasurementView,
    RecipeReplayRequest,
    RecipeView,
)
from ..schemas import JobView
from .compute import agent_job_view, operation_key
from .context import AgentDependencies


class MeasurementPage(BaseModel):
    items: list[MeasurementView]
    total: int
    next_offset: int | None


def _scope(deps: AgentDependencies, observation_ids: list[str]) -> None:
    deps.check_binding()
    expected = deps.experiment_id or (deps.context or {}).get("experiment_id")
    for identifier in observation_ids:
        observation = deps.workspace.get("observation", identifier)
        if expected and observation["parent_id"] != expected:
            raise UserError("分析观测须属于当前任务的实验", "experiment_binding_mismatch", 409)


async def _submit(ctx, request, submit, *, identity: str = ""):
    deps = ctx.deps
    deps.check_binding()
    digest = payload_hash({"request": request.model_dump(mode="json"), "identity": identity})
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
            result = submit(operation_key=key, owner_run_id=ctx.run_id or deps.run_id, request_hash=digest)
            return agent_job_view(result)
    except UserError as error:
        raise ModelRetry(error.title) from error


def phenotyping_tools(*, read_only: bool = False) -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def read_phenotype_algorithms(ctx: RunContext[AgentDependencies]) -> list[AlgorithmView]:
        """Read implemented formulas, band requirements and units; never substitute a plot detector for vegetation."""
        from ..services.phenotyping import catalog

        ctx.deps.check_binding()
        return catalog()

    @tools.tool
    def read_measurements(
        ctx: RunContext[AgentDependencies], observation_id: str | None = None,
        offset: int = 0, latest: bool = True,
    ) -> MeasurementPage:
        """Read 100 saved measurements with QC and provenance. Paginate for more. Pass analysis_key
        as the analysis trait selector to choose the exact variable and method. Null means missing."""
        from ..services.phenotyping import list_measurements

        deps = ctx.deps
        deps.check_binding()
        identifier = observation_id or deps.observation_id
        if identifier:
            _scope(deps, [identifier])
        values = list_measurements(
            deps.workspace, observation_id=identifier,
            experiment_id=None if identifier else deps.experiment_id, latest=latest,
        )
        start = max(offset, 0)
        page = values[start:start + 100]
        return MeasurementPage(items=page, total=len(values), next_offset=(
            start + len(page) if start + len(page) < len(values) else None
        ))

    @tools.tool
    def read_phenotype_recipes(ctx: RunContext[AgentDependencies]) -> list[RecipeView]:
        """Read verified, versioned methods. Replaying revalidates new bands, input and saved plot revisions."""
        from ..services.phenotyping import list_recipes

        ctx.deps.check_binding()
        return list_recipes(ctx.deps.workspace)[:100]

    if read_only:
        return tools

    @tools.tool
    async def submit_phenotype_measurement(
        ctx: RunContext[AgentDependencies], request: MeasurementRequest,
    ) -> JobView:
        """Submit saved plots × raster measurements. RGB permits coverage/ExG/VARI; NIR indices need actual bands.

        ExG uses normalized RGB; coverage counts ExG > threshold over valid non-shadow pixels.
        Inspect actual Job, QC and artifacts before reporting values or saving a Recipe.
        """
        from ..services.phenotyping import submit_measurement

        deps = ctx.deps
        try:
            _scope(deps, [request.observation_id])
            if deps.observation_id and request.observation_id != deps.observation_id:
                raise UserError("测量须使用任务绑定的观测，跨日期请复用方法创建明确的新任务", "observation_binding_mismatch", 409)
            context = deps.context or {}
            source = next((row for row in context.get("datasets", [])
                           if row["id"] == request.dataset_id), None)
            return await _submit(ctx, request, lambda **options: submit_measurement(
                deps.workspace, deps.jobs, deps.plots, request,
                observation_revision=context.get("revision"),
                dataset_revision=source.get("revision") if source else None,
                plot_revision=context.get("plot_revision"), **options,
            ))
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    def save_phenotype_recipe(
        ctx: RunContext[AgentDependencies], job_id: str, name: str,
    ) -> RecipeView:
        """Save a method only from a successfully published, validated measurement Job; preserve its evidence."""
        from ..services.phenotyping import save_recipe

        ctx.deps.check_binding()
        try:
            return save_recipe(ctx.deps.workspace, job_id, name)
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    async def replay_phenotype_recipe(
        ctx: RunContext[AgentDependencies], recipe_id: str, request: RecipeReplayRequest,
    ) -> JobView:
        """Rebind a saved scientific method to an explicit observation and raster; creates a new persistent Job."""
        from ..services.phenotyping import replay_recipe

        deps = ctx.deps
        try:
            _scope(deps, [request.observation_id])
            return await _submit(ctx, request, lambda **options: replay_recipe(
                deps.workspace, deps.jobs, deps.plots, recipe_id, request, **options,
            ), identity=recipe_id)
        except UserError as error:
            raise ModelRetry(error.title) from error

    return tools


def analysis_tools(*, read_only: bool = False) -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def read_phenotype_analysis(
        ctx: RunContext[AgentDependencies], analysis_id: str | None = None,
    ) -> dict:
        """Read analysis evidence. Long arrays are bounded to 100 items; full JSON/CSV stays in registered files."""
        from ..services.analysis import list_analyses

        ctx.deps.check_binding()
        if not analysis_id:
            values = list_analyses(ctx.deps.workspace)
            return {"items": [{key: row.model_dump().get(key) for key in (
                "id", "kind", "title", "job_id", "created_at", "files",
            )} for row in values[:100]], "total": len(values)}
        result = dict(ctx.deps.workspace.get("analysis", analysis_id)["data"])
        summary = dict(result.get("result", {}))
        truncated = {}
        for key, value in summary.items():
            if isinstance(value, list) and len(value) > 100:
                truncated[key] = len(value)
                summary[key] = value[:100]
        return result | {"result": summary, "truncated_arrays": truncated}

    if read_only:
        return tools

    @tools.tool
    async def submit_phenotype_analysis(
        ctx: RunContext[AgentDependencies], request: AnalysisRequest,
    ) -> JobView:
        """Submit actual saved measurement statistics: correlation, regression, trend, distribution, screening or geodetector.

        Align dates by experiment + plot_code. Preserve units, missing values, QC and duplicate handling.
        Regression R²/RMSE describe fit samples, never independent prediction accuracy.
        """
        from ..services.analysis import submit_analysis

        deps = ctx.deps
        try:
            _scope(deps, request.observation_ids)
            return await _submit(ctx, request, lambda **options: submit_analysis(
                deps.workspace, deps.jobs, request, **options,
            ))
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    async def submit_phenotype_report(
        ctx: RunContext[AgentDependencies], request: ReportRequest,
    ) -> JobView:
        """Create a DOCX report and evidence manifest from saved analysis IDs through a persistent Job."""
        from ..services.analysis import submit_report

        deps = ctx.deps
        return await _submit(ctx, request, lambda **options: submit_report(
            deps.workspace, deps.jobs, request, **options,
        ))

    return tools
