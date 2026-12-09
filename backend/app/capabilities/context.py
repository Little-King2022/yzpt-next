from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..core import UserError
from ..db import Workspace
from ..services.observations import (
    ObservationSummary,
    list_observations,
    observation_summary,
    saved_plot_counts,
)


@dataclass
class AgentDependencies:
    workspace: Workspace
    run_id: str
    observation_id: str | None
    check_binding: Callable[[], None]
    jobs: Any = None
    access: Any = None
    plots: Any = None
    context: dict | None = None
    step_store: Any = None
    predecessor_ids: tuple[str, ...] = ()
    read_only: bool = False
    experiment_id: str | None = None
    conversation_id: str | None = None
    memory_settings: dict | None = None
    task_id: str | None = None


class ObservationRef(BaseModel):
    id: str
    name: str
    experiment_id: str
    revision: str
    plot_count: int = 0


class WorkspaceContext(BaseModel):
    project_id: str
    project_name: str
    observation_id: str | None
    hierarchy: dict = Field(default_factory=dict)
    observations: list[ObservationRef] = Field(default_factory=list)
    observation_count: int = 0
    next_offset: int | None = None
    saved_plot_count: int = Field(default=0, description="Total saved plot records across ALL project observations, not just this page. Repeated observations are separate records, not deduplicated physical plots.")
    observation_plot_count: int | None = Field(default=None, description="Saved plots in the run-bound observation; null if no observation is bound.")


def workspace_context(workspace: Workspace, offset: int = 0, observation_id: str | None = None,
                      experiment_id: str | None = None, *, allow_missing_binding: bool = False,
                      filter_experiment: bool = False) -> WorkspaceContext:
    """Saved project facts and a page of observations for both Agent and MCP callers."""
    from ..services.project_context import project_facts
    project = workspace.list("project")[0]
    offset = max(offset, 0)
    observations = list_observations(workspace, experiment_id if filter_experiment else None)
    counts = saved_plot_counts(workspace)
    page = observations[offset:offset + 50]
    hierarchy = project_facts(workspace, observation_id, experiment_id,
                              allow_missing_binding=allow_missing_binding)
    return WorkspaceContext(
        project_id=project["id"], project_name=project["name"],
        observation_id=observation_id,
        hierarchy=hierarchy,
        observations=[ObservationRef(
            id=item["id"], name=item["name"], experiment_id=item["parent_id"],
            revision=item["updated_at"],
            plot_count=counts.get(item["id"], 0),
        ) for item in page], observation_count=len(observations),
        saved_plot_count=hierarchy["project_plot_record_count"],
        observation_plot_count=hierarchy["observation_plot_count"],
        next_offset=offset + len(page) if offset + len(page) < len(observations) else None,
    )


def context_tools(*, code_workspace: bool = False, backend_maintenance: bool = False,
                  native_files: bool = False,
                  project_context: bool = True) -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def discover_capabilities(
        ctx: RunContext[AgentDependencies], capability_id: str | None = None,
    ) -> list[dict]:
        """Discover implemented capabilities; request an ID to read its actual typed schemas."""
        from .compute import CapabilitySummary, capability_catalog

        ctx.deps.check_binding()
        entries = capability_catalog()
        if native_files:
            entries.append(CapabilitySummary(
                capability_id="native_files", effect="read" if ctx.deps.read_only else "write",
                execution="metadata", requirements=["workspace_file_path", "trash_by_default"],
            ))
        if code_workspace:
            entries += [
                CapabilitySummary(
                    capability_id="code_workspace", effect="read" if ctx.deps.read_only else "write",
                    execution="metadata", requirements=["conversation_draft_relative_path"],
                ),
                CapabilitySummary(
                    capability_id="backend_maintenance", effect="write", execution="metadata",
                    requirements=["active_user_task", "reproducible_capability_gap_or_explicit_source_change",
                                  "electron_development_supervisor", "independent_rollback"],
                    availability="available" if backend_maintenance else "unavailable",
                ),
            ]
        return [entry.model_dump() if capability_id else entry.model_dump(
            exclude={"input_schema", "output_schema"},
        ) for entry in entries
            if (capability_id is None or entry.capability_id == capability_id)
            and (not ctx.deps.read_only or entry.effect == "read")]

    if not project_context:
        return tools

    @tools.tool
    def read_workspace_context(
        ctx: RunContext[AgentDependencies], offset: int = 0,
    ) -> WorkspaceContext:
        """Read project context and authoritative digital plot counts, without geometry or pixels.

        observation_plot_count answers the current observation count; saved_plot_count is
        the whole-project record total, independent of pagination. Do not count crop files.
        """
        deps = ctx.deps
        deps.check_binding()
        return workspace_context(deps.workspace, offset, deps.observation_id, deps.experiment_id,
                                 allow_missing_binding=True)

    @tools.tool
    def read_observation(
        ctx: RunContext[AgentDependencies], observation_id: str, offset: int = 0,
    ) -> ObservationSummary:
        """Read saved observation and dataset metadata, including CRS and bands; never raster pixels."""
        ctx.deps.check_binding()
        try:
            return observation_summary(ctx.deps.workspace, observation_id, max(offset, 0))
        except UserError as error:
            if error.code != "not_found":
                raise
            raise ModelRetry(
                f"观测 ID {observation_id!r} 不存在或已删除。请从新鲜绑定或 list_classic_pages(include_targets=true) "
                "复制完整 ID 后重试；不要缩写或猜测 ID。导航菜单可直接用 show_classic_pages(pages=[...])，无需逐个读取观测。"
            ) from error

    return tools
