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
from ..workflow_models import (
    BatchRequest,
    ComparisonRequest,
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
        offset: int = 0, latest: bool = True, trait: str | None = None,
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
        if trait:
            values = [row for row in values if trait in (row["trait"], row["analysis_key"])]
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

    @tools.tool
    def preflight_phenotype_batch(ctx: RunContext[AgentDependencies], request: BatchRequest) -> list[ReadinessItem]:
        """Check each explicitly selected observation and raster. Capture the version tokens before submitting."""
        from ..services.workflow_results import batch_preflight

        _scope(ctx.deps, [row.observation_id for row in request.items])
        with ctx.deps.workspace.lock:
            return batch_preflight(ctx.deps.workspace, ctx.deps.plots, request)[0]

    @tools.tool
    def read_phenotype_batch(ctx: RunContext[AgentDependencies], batch_id: str) -> VersionedView:
        """Read durable item and publication states before describing the outcome of a batch."""
        from ..services.workflow_results import read_batch

        ctx.deps.check_binding()
        return read_batch(ctx.deps.workspace, batch_id)

    if read_only:
        return tools

    @tools.tool
    async def submit_phenotype_batch(ctx: RunContext[AgentDependencies], request: BatchRequest) -> VersionedView:
        """Submit a frozen same-trial batch. Ready items run independently on the shared Job queue."""
        from ..services.workflow_results import submit_batch

        deps = ctx.deps
        key = operation_key(ctx)
        await annotate_tool_effect(deps.step_store, ctx, idempotency_key=key)
        with deps.workspace.lock:
            _scope(deps, [row.observation_id for row in request.items])
            return submit_batch(deps.workspace, deps.jobs, deps.plots, request, key=key,
                                owner_run_id=ctx.run_id or deps.run_id)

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
        """List completed analyses when analysis_id is omitted. Otherwise use an analysis ID from that list,
        not a phenotype_result_set, measurement_batch or Job ID. Long arrays are bounded to 100 items."""
        from ..services.analysis import list_analyses

        ctx.deps.check_binding()
        if not analysis_id:
            values = list_analyses(ctx.deps.workspace)
            return {"items": [{key: row.model_dump().get(key) for key in (
                "id", "kind", "title", "job_id", "created_at", "files",
            )} for row in values[:100]], "total": len(values)}
        try:
            result = dict(ctx.deps.workspace.get("analysis", analysis_id)["data"])
        except UserError as error:
            if error.code != "not_found":
                raise
            raise UserError(
                "找不到该表型分析。请省略 analysis_id 列出已完成的分析，再使用其中的分析 ID。"
                "表型结果集 ID 用于分析输入的 result_set_id。", error.code, error.status,
            ) from error
        summary = dict(result.get("result", {}))
        truncated = {}
        for key, value in summary.items():
            if isinstance(value, list) and len(value) > 100:
                truncated[key] = len(value)
                summary[key] = value[:100]
        return result | {"result": summary, "truncated_arrays": truncated}

    @tools.tool
    def preflight_phenotype_analysis(ctx: RunContext[AgentDependencies], request: AnalysisRequest) -> dict:
        """Check the exact analysis scope and return a version token for submission."""
        from ..services.analysis import analysis_readiness

        _scope(ctx.deps, request.observation_ids)
        return analysis_readiness(ctx.deps.workspace, request)

    @tools.tool
    def read_trial_workflow(ctx: RunContext[AgentDependencies], experiment_id: str) -> dict:
        """List saved layout, design, comparisons, batches, result sets, field observations and selections.
        Use read_phenotype_result_set for a saved set's scope and source Jobs, and read_measurements
        for actual measurement rows. A result set selects inputs, not a completed analysis."""
        ctx.deps.check_binding()
        ctx.deps.workspace.get("experiment", experiment_id)
        return {kind: [{"id": row["id"], "name": row["name"], "created_at": row["created_at"]}
                       for row in ctx.deps.workspace.list(kind, experiment_id)[-50:]]
                for kind in ("trial_layout", "trial_assignment", "plot_comparison", "measurement_batch",
                             "phenotype_result_set", "field_book", "field_pairing", "selection_set")}

    @tools.tool
    def read_phenotype_result_set(ctx: RunContext[AgentDependencies], result_set_id: str) -> dict:
        """Read a saved result set's observations, measurement count, overlaps and source Jobs.
        Use this for scope verification; no filesystem scan, native script or analysis preflight
        is needed. Present specific results using show_classic_results."""
        from ..services.workflow_results import result_set_summary

        ctx.deps.check_binding()
        return result_set_summary(ctx.deps.workspace, result_set_id).model_dump()

    @tools.tool
    def read_trial_selection(ctx: RunContext[AgentDependencies], selection_id: str, offset: int = 0) -> dict:
        """Read a bounded page of the saved candidate decisions and their frozen input scope."""
        from ..services.selection import selection_revisions

        deps = ctx.deps
        deps.check_binding()
        data = deps.workspace.get("selection_set", selection_id)["data"]
        offset = max(offset, 0)
        entries = data["entries"][offset:offset + 8]
        revisions = selection_revisions(deps.workspace, selection_id)
        return {"id": selection_id, "name": data["name"], "scope": data["scope"], "total": len(data["entries"]),
                "next_offset": offset + len(entries) if offset + len(entries) < len(data["entries"]) else None,
                "entries": [{key: entry[key] for key in (
                    "id", "label", "date", "decision", "reasons", "observation_id", "treatment",
                )} | {"traits": {key: {k: v for k, v in stat.items() if k != "rows"}
                                 for key, stat in entry["traits"].items()},
                       "revision": revisions.get(entry["id"])} for entry in entries]}

    @tools.tool
    def preview_trial_layout(ctx: RunContext[AgentDependencies], request: LayoutRequest) -> dict:
        """Preview stable plot identities from an explicitly chosen reference and same-trial observations."""
        from ..services.trial_design import trial_layout

        _scope(ctx.deps, [request.reference_id, *request.observation_ids])
        result = trial_layout(ctx.deps.workspace, request)
        return {"token": result["token"], "counts": result["counts"],
                "issues": [row for row in result["links"] if row["state"] != "matched"][:100]}

    @tools.tool
    def preview_trial_table(ctx: RunContext[AgentDependencies], request: TableMapping,
                            field_observations: bool = False) -> dict:
        """Preview explicit design/field-book column mappings. Fix row issues before committing the token."""
        from ..services.trial_design import map_trial_table

        ctx.deps.check_binding()
        result = map_trial_table(ctx.deps.workspace, request,
                                 "field_book" if field_observations else "trial_assignment")
        return {"token": result["token"], "rows": len(result["records"]), "blocked": result["blocked"],
                "issues": [row for row in result["records"] if row["issues"]][:50]}

    if read_only:
        return tools

    @tools.tool
    def save_trial_layout(ctx: RunContext[AgentDependencies], request: LayoutRequest) -> dict:
        """Save the exact preview token. Associations do not rewrite observation polygons."""
        from ..services.trial_design import trial_layout

        _scope(ctx.deps, [request.reference_id, *request.observation_ids])
        result = trial_layout(ctx.deps.workspace, request, commit=True)
        return {"id": result["id"], "counts": result["data"]["counts"]}

    @tools.tool
    def save_trial_table(ctx: RunContext[AgentDependencies], request: TableMapping,
                         field_observations: bool = False) -> dict:
        """Save a validated design assignment or field observation import from its preview token."""
        from ..services.trial_design import map_trial_table

        ctx.deps.check_binding()
        result = map_trial_table(ctx.deps.workspace, request,
                                 "field_book" if field_observations else "trial_assignment", commit=True)
        return {"id": result["id"], "rows": len(result["data"]["records"])}

    @tools.tool
    def save_plot_comparison(ctx: RunContext[AgentDependencies], request: ComparisonRequest) -> dict:
        """Freeze exact cross-date images and boundaries for a trial plot. Read the evidence in the workbench."""
        from ..services.plot_comparison import prepare_comparison

        _scope(ctx.deps, [item.observation_id for item in request.inputs])
        result = prepare_comparison(ctx.deps.workspace, request)
        return {"id": result["id"], "name": result["data"]["name"], "observations": len(request.inputs)}

    @tools.tool
    def review_phenotype_measurement(ctx: RunContext[AgentDependencies], measurement_id: str,
                                     request: ReviewRequest) -> VersionedView:
        """Append a purpose-specific review with a reason. Use only with user authorization."""
        from ..services.workflow_results import save_review

        deps = ctx.deps
        measurement = deps.workspace.get("trait_measurement", measurement_id)["data"]
        _scope(deps, [measurement["observation_id"]])
        return save_review(deps.workspace, measurement_id, request, ctx.run_id or deps.run_id)

    @tools.tool
    def save_phenotype_result_set(ctx: RunContext[AgentDependencies], request: ResultSetRequest) -> dict:
        """Freeze explicit Job sources, coverage and any user-selected overlap priority."""
        from ..services.workflow_results import create_result_set

        ctx.deps.check_binding()
        result = create_result_set(ctx.deps.workspace, request)
        return {"id": result["id"], "coverage": result["data"]["coverage"],
                "overlaps": len(result["data"]["conflicts"])}

    @tools.tool
    def pair_field_observations(ctx: RunContext[AgentDependencies], request: PairingRequest) -> dict:
        """Evaluate measured and image values in a frozen same-plot pairing. Report descriptive errors."""
        from ..services.selection import field_pairing

        ctx.deps.check_binding()
        result = field_pairing(ctx.deps.workspace, request)
        return {"id": result["id"], **{key: result["data"][key] for key in (
            "n", "bias", "mae", "rmse", "independent_plots", "validation",
        )}, "excluded": len(result["data"]["excluded"])}

    @tools.tool
    def save_trial_selection(ctx: RunContext[AgentDependencies], request: SelectionRequest) -> dict:
        """Create a frozen candidate list using confirmed assignments or explicit plot-level criteria."""
        from collections import Counter

        from ..services.selection import build_selection

        _scope(ctx.deps, request.observation_ids)
        result = build_selection(ctx.deps.workspace, request)
        return {"type": "selection_set", "id": result["id"], "name": result["data"]["name"],
                "counts": dict(Counter(row["decision"] for row in result["data"]["entries"])),
                "scope": result["data"]["scope"]}

    @tools.tool
    def decide_trial_selection(ctx: RunContext[AgentDependencies], selection_id: str,
                               request: DecisionRequest) -> VersionedView:
        """Append a user-authorized keep/reject/review decision, with a stated reason and previous revision."""
        from ..services.selection import save_decision

        deps = ctx.deps
        deps.check_binding()
        return save_decision(deps.workspace, selection_id, request, ctx.run_id or deps.run_id)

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
        """Create DOCX and evidence files from saved analysis_ids or selection_ids through a persistent Job."""
        from ..services.analysis import submit_report

        deps = ctx.deps
        return await _submit(ctx, request, lambda **options: submit_report(
            deps.workspace, deps.jobs, request, **options,
        ))

    @tools.tool
    async def submit_selection_report(ctx: RunContext[AgentDependencies], selection_id: str, title: str) -> JobView:
        """Export a saved selection_set as DOCX, CSV, plot map, chart, and a frozen evidence manifest.

        Supply the selection ID (not a Job ID). This creates a report Job and does not change the selection.
        """
        from ..services.analysis import submit_report

        deps = ctx.deps
        deps.check_binding()
        selected = deps.workspace.get("selection_set", selection_id)["data"]
        _scope(deps, selected["scope"]["observation_ids"])
        request = ReportRequest(selection_ids=[selection_id], title=title)
        return await _submit(ctx, request, lambda **options: submit_report(
            deps.workspace, deps.jobs, request, **options,
        ))

    return tools
