from __future__ import annotations

from pydantic import BaseModel
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset
from sqlalchemy import select
from sqlalchemy.orm import aliased

from ..core import UserError
from ..db import Entity
from ..schemas import ElevationMetadata
from ..services.presentation import (
    RasterRenameRequest,
    RasterRenameResult,
    raster_role,
    rename_rasters,
)
from .context import AgentDependencies


class ObservationRaster(BaseModel):
    experiment_id: str
    observation_id: str
    observation_name: str
    observed_at: str
    dataset_id: str
    name: str
    revision: str
    role: str
    vertical_unit: str = ""
    vertical_datum: str = ""
    growth_stage: str | None = None


class ObservationRasterPage(BaseModel):
    rasters: list[ObservationRaster]
    next_offset: int | None


def observation_raster_tools(*, read_only: bool = False) -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies](max_retries=3)

    @tools.tool
    def list_observation_rasters(
        ctx: RunContext[AgentDependencies], observation_id: str | None = None,
        experiment_id: str | None = None, offset: int = 0,
    ) -> ObservationRasterPage:
        """List saved raster display names, IDs, revisions and recorded roles (rgb, dsm, etc.).

        Specify an observation or experiment when named by the user. With neither ID, list the
        run's experiment, or the project if unbound. Follow next_offset with the same scope.
        An empty role is unknown: never infer DSM from the number of bands alone.
        """
        deps = ctx.deps
        ws = deps.workspace
        offset = max(0, offset)
        limit = 50
        with ws.session() as session:
            deps.check_binding()
            try:
                if observation_id is not None:
                    observation = ws.get("observation", observation_id)
                    if experiment_id and observation["parent_id"] != experiment_id:
                        raise ModelRetry("指定观测不属于该试验，请核对完整 ID")
                else:
                    experiment_id = experiment_id or deps.experiment_id
                if experiment_id is not None:
                    ws.get("experiment", experiment_id)
            except UserError as error:
                raise ModelRetry("找不到指定试验或观测，请用 read_workspace_context 核对完整 ID") from error
            observation_row = aliased(Entity)
            query = select(Entity, observation_row).join(
                observation_row, Entity.parent_id == observation_row.id,
            ).where(
                Entity.kind == "dataset", Entity.deleted_at.is_(None),
                Entity.data["kind"].as_string() == "raster",
                observation_row.kind == "observation", observation_row.deleted_at.is_(None),
            )
            if observation_id is not None:
                query = query.where(observation_row.id == observation_id)
            if experiment_id is not None:
                query = query.where(observation_row.parent_id == experiment_id)
            rows = session.execute(query.order_by(
                observation_row.created_at, observation_row.id, Entity.created_at, Entity.id,
            ).offset(offset).limit(limit + 1)).all()
            return ObservationRasterPage(
                rasters=[ObservationRaster(
                    experiment_id=observation.parent_id or "", observation_id=observation.id,
                    observation_name=observation.name, observed_at=observation.data.get("observed_at", ""),
                    dataset_id=dataset.id, name=dataset.name, revision=dataset.updated_at,
                    role=raster_role(dataset.data),
                    vertical_unit=dataset.data.get("meta", {}).get("vertical_unit") or "",
                    vertical_datum=dataset.data.get("meta", {}).get("vertical_datum") or "",
                    growth_stage=observation.data.get("growth_stage"),
                ) for dataset, observation in rows[:limit]],
                next_offset=offset + limit if len(rows) > limit else None,
            )

    if read_only:
        return tools

    @tools.tool
    def set_raster_elevation_metadata(ctx: RunContext[AgentDependencies], dataset_id: str,
                                      metadata: ElevationMetadata) -> ObservationRaster:
        """Register a source DSM or bare-ground DTM using documented units and vertical datum.
        Never infer vertical units from horizontal CRS or invent matching datums."""
        from ..services.elevation import save_elevation

        deps = ctx.deps
        with deps.workspace.lock:
            deps.check_binding()
            try:
                dataset = deps.workspace.get("dataset", dataset_id)
                obs = deps.workspace.get("observation", dataset["parent_id"])
                expected = deps.experiment_id or (deps.context or {}).get("experiment_id")
                if deps.read_only or (expected and obs["parent_id"] != expected):
                    raise ModelRetry("高程资料须属于当前可编辑的试验")
                result = save_elevation(deps.workspace, dataset_id, metadata)
                return ObservationRaster(experiment_id=obs["parent_id"], observation_id=obs["id"],
                    observation_name=obs["name"], observed_at=obs["data"]["observed_at"],
                    dataset_id=dataset_id, name=result["name"], revision=result["updated_at"],
                    role=metadata.data_role, vertical_unit=metadata.vertical_unit,
                    vertical_datum=metadata.vertical_datum.strip(), growth_stage=obs["data"].get("growth_stage"))
            except UserError as error:
                raise ModelRetry(error.title) from error

    @tools.tool
    def rename_observation_rasters(
        ctx: RunContext[AgentDependencies], request: RasterRenameRequest,
    ) -> list[RasterRenameResult]:
        """Apply explicitly requested raster display-name edits in one batch, including across observations.

        Use list_observation_rasters for exact owner IDs and revisions. Preserve existing name text
        when appending a requested label and skip matching labels. Only the display name is saved.
        If a record has changed, re-read it and check whether the requested edit still applies.
        """
        deps = ctx.deps
        if deps.read_only:
            raise ModelRetry("只读模式不能重命名影像")
        with deps.workspace.lock:
            deps.check_binding()
            try:
                return rename_rasters(deps.workspace, request, run_id=ctx.run_id or deps.run_id)
            except UserError as error:
                raise ModelRetry(error.title) from error

    return tools
