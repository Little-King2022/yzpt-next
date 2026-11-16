from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..db import Workspace
from ..services.observations import ObservationSummary, list_observations, observation_summary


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


class ObservationRef(BaseModel):
    id: str
    name: str
    experiment_id: str
    revision: str


class WorkspaceContext(BaseModel):
    project_id: str
    project_name: str
    observation_id: str | None
    observations: list[ObservationRef] = Field(default_factory=list)
    observation_count: int = 0
    next_offset: int | None = None


def context_tools() -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def discover_capabilities(
        ctx: RunContext[AgentDependencies], capability_id: str | None = None,
    ) -> list[dict]:
        """Discover implemented capabilities; request an ID to read its actual typed schemas."""
        from .compute import capability_catalog

        ctx.deps.check_binding()
        return [entry.model_dump() if capability_id else entry.model_dump(
            exclude={"input_schema", "output_schema"},
        ) for entry in capability_catalog()
            if (capability_id is None or entry.capability_id == capability_id)
            and (not ctx.deps.read_only or entry.effect == "read")]

    @tools.tool
    def read_workspace_context(
        ctx: RunContext[AgentDependencies], offset: int = 0,
    ) -> WorkspaceContext:
        """Read saved project and observation references. Does not read raster pixels."""
        deps = ctx.deps
        deps.check_binding()
        project = deps.workspace.list("project")[0]
        offset = max(offset, 0)
        observations = list_observations(deps.workspace)
        page = observations[offset:offset + 50]
        return WorkspaceContext(
            project_id=project["id"], project_name=project["name"],
            observation_id=deps.observation_id,
            observations=[ObservationRef(
                id=item["id"], name=item["name"], experiment_id=item["parent_id"],
                revision=item["updated_at"],
            ) for item in page], observation_count=len(observations),
            next_offset=offset + len(page) if offset + len(page) < len(observations) else None,
        )

    @tools.tool
    def read_observation(
        ctx: RunContext[AgentDependencies], observation_id: str, offset: int = 0,
    ) -> ObservationSummary:
        """Read saved observation and dataset metadata, including CRS and bands; never raster pixels."""
        ctx.deps.check_binding()
        return observation_summary(ctx.deps.workspace, observation_id, max(offset, 0))

    return tools
