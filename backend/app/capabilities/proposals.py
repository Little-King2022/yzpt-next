from __future__ import annotations

from pydantic import Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.step_persistence import annotate_tool_effect

from ..agent.proposals import PlotChange, PlotContext, ProposalCreate, Proposals, ProposalView
from ..core import UserError
from .context import AgentDependencies


def proposal_tools(*, read_only: bool = False) -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def read_plot_context(
        ctx: RunContext[AgentDependencies],
        plot_ids: list[str] | None = None,
        offset: int = Field(default=0, ge=0),
        limit: int = Field(default=10, ge=1, le=25),
    ) -> PlotContext:
        """Read bound saved plots and global revision/draft token. Filter plot_ids for targeted edits.

        Returns a bounded page, total_count and next_offset. properties.name is the display
        name (may be absent on imported plots); properties.variety is the cultivar, not its name.
        The draft token always covers the entire observation, including when filtering.
        """
        ctx.deps.check_binding()
        if not ctx.deps.observation_id:
            raise ModelRetry("任务未绑定观测")
        result = Proposals(ctx.deps.workspace, ctx.deps.plots).context(ctx.deps.observation_id)
        features = result.collection.features
        if plot_ids is not None:
            wanted = set(plot_ids)
            features = [item for item in features if item.id in wanted]
            if {item.id for item in features} != wanted:
                raise ModelRetry("部分小区不属于当前观测，请核对小区编号")
        total = len(features)
        result.collection = result.collection.model_copy(
            update={"features": features[offset : offset + limit]}
        )
        result.total_count = total
        result.next_offset = offset + limit if offset + limit < total else None
        return result

    if read_only:
        return tools

    @tools.tool
    async def propose_plot_changes(
        ctx: RunContext[AgentDependencies],
        title: str,
        base_revision: int,
        base_draft_revision: str,
        changes: list[PlotChange],
    ) -> ProposalView:
        """Apply task-authorized plot attribute/geometry changes only when versions match.

        Read plot context first. Existing unsaved edits or manual takeover retain a conflict
        proposal and never overwrite the user's draft. No fixed approval step for conflict-free
        authorized changes. Do not invent traits or scientific measurements.
        properties is a partial merge: use {"name": "..."} for a display name, and omit geometry
        to preserve boundaries. Missing name on an imported plot can be added. Return applied
        means saved; conflict means no write and requires refreshed context/manual resolution.
        """
        deps = ctx.deps
        deps.check_binding()
        if not deps.observation_id or not ctx.tool_call_id:
            raise ModelRetry("任务缺少观测或工具编号")
        key = f"proposal:{ctx.run_id or deps.run_id}:{ctx.tool_call_id}"
        await annotate_tool_effect(deps.step_store, ctx, idempotency_key=key)
        try:
            result = Proposals(deps.workspace, deps.plots).create(
                ProposalCreate(
                    request_id=ctx.tool_call_id,
                    run_id=ctx.run_id or deps.run_id,
                    observation_id=deps.observation_id,
                    title=title,
                    base_revision=base_revision,
                    base_draft_revision=base_draft_revision,
                    changes=changes,
                )
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        await annotate_tool_effect(
            deps.step_store, ctx, idempotency_key=key, effect_summary=result["id"]
        )
        return ProposalView.model_validate(result)

    return tools
