"""Agent tools for the shared explorer display order of experiments, observations and layers."""
from __future__ import annotations

from pydantic import BaseModel
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..core import UserError
from ..services.observations import list_observations
from ..services.ordering import (
    PLOT_LAYER,
    LayerEntry,
    arrange_experiments,
    arrange_layers,
    arrange_observations,
    layer_order,
    sort_experiments,
)
from .context import AgentDependencies


class OrderedItem(BaseModel):
    id: str
    name: str
    code: str = ""
    observed_at: str | None = None


class DisplayOrder(BaseModel):
    experiments: list[OrderedItem]
    experiment_id: str | None = None
    observations: list[OrderedItem] | None = None
    observation_id: str | None = None
    layers: list[LayerEntry] | None = None


def _experiments(ws) -> list[OrderedItem]:
    return [OrderedItem(id=item["id"], name=item["name"], code=item["code"])
            for item in sort_experiments(ws.list("experiment"))]


def _observations(ws, experiment_id: str) -> list[OrderedItem]:
    return [OrderedItem(id=item["id"], name=item["name"], code=item["code"],
                        observed_at=item["data"].get("observed_at"))
            for item in list_observations(ws, experiment_id)]


def ordering_tools(*, read_only: bool = False) -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies](max_retries=3)

    @tools.tool
    def read_display_order(ctx: RunContext[AgentDependencies], experiment_id: str | None = None,
                           observation_id: str | None = None) -> DisplayOrder:
        """Read the explorer order shared with Classic, top to bottom.

        Always returns experiments. With experiment_id also returns its observations; with
        observation_id also returns that observation's layers, where id 'plots' is the digital
        plot layer and higher layers draw above lower ones on the map.
        """
        deps = ctx.deps
        deps.check_binding()
        ws = deps.workspace
        try:
            if observation_id:
                experiment_id = experiment_id or ws.get("observation", observation_id)["parent_id"]
            return DisplayOrder(
                experiments=_experiments(ws), experiment_id=experiment_id,
                observations=_observations(ws, experiment_id) if experiment_id else None,
                observation_id=observation_id,
                layers=layer_order(ws, observation_id) if observation_id else None,
            )
        except UserError as error:
            raise ModelRetry("找不到指定试验或观测，请用 read_workspace_context 核对完整 ID") from error

    if read_only:
        return tools

    @tools.tool
    def arrange_experiments_order(ctx: RunContext[AgentDependencies],
                                  experiment_ids: list[str] | None) -> list[OrderedItem]:
        """Set the explorer order of ALL experiments, top to bottom, by exact IDs.

        Pass null to restore creation order. Only display order changes; no records are edited.
        Read read_display_order first and include every experiment exactly once.
        """
        deps = ctx.deps
        with deps.workspace.lock:
            deps.check_binding()
            try:
                arrange_experiments(deps.workspace, experiment_ids)
            except UserError as error:
                raise ModelRetry(error.title) from error
            return _experiments(deps.workspace)

    @tools.tool
    def arrange_observations_order(ctx: RunContext[AgentDependencies], experiment_id: str,
                                   observation_ids: list[str] | None) -> list[OrderedItem]:
        """Set the explorer order of ALL observations in one experiment, top to bottom.

        Pass null to restore observation-date order. Observations cannot move to another
        experiment. Only display order changes; time-series analyses still use observation dates.
        """
        deps = ctx.deps
        with deps.workspace.lock:
            deps.check_binding()
            try:
                arrange_observations(deps.workspace, experiment_id, observation_ids)
            except UserError as error:
                raise ModelRetry(error.title) from error
            return _observations(deps.workspace, experiment_id)

    @tools.tool
    def arrange_observation_layers(ctx: RunContext[AgentDependencies], observation_id: str,
                                   layer_ids: list[str]) -> list[LayerEntry]:
        """Set an observation's complete layer order, TOP TO BOTTOM, including 'plots'.

        Include every listed dataset ID and the 'plots' token for the digital plot layer, which
        may sit between rasters. Only map drawing and list order change: no pixels, plot
        geometries or measurements. Use read_display_order for the current IDs.
        """
        deps = ctx.deps
        with deps.workspace.lock:
            deps.check_binding()
            try:
                return arrange_layers(deps.workspace, observation_id, layer_ids,
                                      run_id=ctx.run_id or deps.run_id)
            except UserError as error:
                raise ModelRetry(f"{error.title}（数字小区图层的 ID 为 '{PLOT_LAYER}'）") from error

    return tools
