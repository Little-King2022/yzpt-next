"""Explorer display order for experiments, observations and observation layers.

Positions are presentation metadata shared by Classic and the Agent. Experiment and observation
positions never bump ``updated_at``: that revision guards metadata drafts and Proposals, and a
reorder must not invalidate them. Layer order reuses the dataset ``style.order`` (higher is drawn
on top); the digital plot layer keeps its slot in ``observation.data.plot_layer_order`` and stays
above every dataset until it is explicitly arranged.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import UserError, now
from ..db import Entity, RunEvent, Workspace
from ..schemas import StrictModel

PLOT_LAYER = "plots"
# Crops are listed under their observation in the tree, not in the layer list.
UNLISTED_DATASETS = {"plot_crop"}


class ExperimentArrange(StrictModel):
    experiment_ids: list[str] | None = Field(
        default=None, max_length=2000,
        description="Every experiment ID, top to bottom; null restores creation order.")


class ObservationArrange(StrictModel):
    experiment_id: str = Field(min_length=1)
    observation_ids: list[str] | None = Field(
        default=None, max_length=2000,
        description="Every observation ID of the experiment, top to bottom; null restores date order.")


class LayerArrange(StrictModel):
    layer_ids: list[str] = Field(
        min_length=1, max_length=2000,
        description="Every listed dataset ID plus 'plots' for the digital plot layer, top to bottom.")


class LayerEntry(BaseModel):
    id: str
    kind: Literal["plots", "raster", "table", "pointcloud", "vector", "other"]
    name: str
    order: int | None = None


def _position(record: dict) -> int | None:
    value = record["data"].get("position")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def sort_experiments(records: list[dict]) -> list[dict]:
    """Arranged experiments first, then unarranged ones in creation order (stable input order)."""
    return sorted(records, key=lambda item: (_position(item) is None, _position(item) or 0))


def sort_observations(records: list[dict]) -> list[dict]:
    """Arranged observations first, then the rest by observation date and creation order."""
    return sorted(records, key=lambda item: (
        _position(item) is None, _position(item) or 0, str(item["data"].get("observed_at") or ""),
    ))


def _without_position(data: dict) -> dict:
    return {key: value for key, value in data.items() if key != "position"}


def _rows(session: Session, kind: str, parent_id: str | None = None) -> list[Entity]:
    query = select(Entity).where(Entity.kind == kind, Entity.deleted_at.is_(None))
    if parent_id is not None:
        query = query.where(Entity.parent_id == parent_id)
    return list(session.scalars(query.order_by(Entity.created_at, Entity.id)))


def _require_permutation(requested: list[str], actual: set[str], message: str) -> None:
    if len(requested) != len(set(requested)) or set(requested) != actual:
        raise UserError(message, "invalid_display_order", 409)


def _apply_positions(rows: list[Entity], identifiers: list[str] | None) -> None:
    by_id = {row.id: row for row in rows}
    if identifiers is None:
        for row in rows:
            if "position" in row.data:
                row.data = _without_position(row.data)
        return
    for index, identifier in enumerate(identifiers):
        row = by_id[identifier]
        if row.data.get("position") != index:
            row.data = row.data | {"position": index}


def arrange_experiments(ws: Workspace, experiment_ids: list[str] | None) -> list[dict]:
    """Save the complete top-to-bottom experiment order; ``None`` restores creation order."""
    with ws.session() as session:
        rows = _rows(session, "experiment")
        if experiment_ids is not None:
            _require_permutation(experiment_ids, {row.id for row in rows},
                                 "试验顺序须包含全部试验且不能重复")
        _apply_positions(rows, experiment_ids)
        project = _rows(session, "project")
        ws.audit(session, "experiment.order", project[0].id if project else "",
                 {"experiment_ids": experiment_ids})
        ws.hierarchy_changed(session, "experiment", project[0].id if project else "")
    return sort_experiments(ws.list("experiment"))


def arrange_observations(
    ws: Workspace, experiment_id: str, observation_ids: list[str] | None,
) -> list[dict]:
    """Save one experiment's complete observation order; ``None`` restores date order."""
    with ws.session() as session:
        ws.get("experiment", experiment_id)
        rows = _rows(session, "observation", experiment_id)
        if observation_ids is not None:
            _require_permutation(observation_ids, {row.id for row in rows},
                                 "观测顺序须包含该试验的全部观测且不能重复")
        _apply_positions(rows, observation_ids)
        ws.audit(session, "observation.order", experiment_id, {"observation_ids": observation_ids})
        ws.hierarchy_changed(session, "observation", experiment_id)
    return sort_observations(ws.list("observation", experiment_id))


def _layer_kind(data: dict) -> str:
    kind = data.get("kind", "")
    return kind if kind in {"raster", "table", "pointcloud", "vector"} else "other"


def _dataset_order(data: dict) -> int:
    value = (data.get("style") or {}).get("order", 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _plot_order(observation: dict) -> int | None:
    value = observation["data"].get("plot_layer_order")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def layer_order(ws: Workspace, observation_id: str) -> list[LayerEntry]:
    """Current top-to-bottom layer list of one observation, including the digital plot layer."""
    observation = ws.get("observation", observation_id)
    datasets = [item for item in ws.list("dataset", observation_id)
                if item["data"].get("kind") not in UNLISTED_DATASETS]
    # Stable sort keeps equal orders in creation order, matching the desktop list.
    datasets.sort(key=lambda item: _dataset_order(item["data"]), reverse=True)
    entries = [LayerEntry(id=item["id"], kind=_layer_kind(item["data"]), name=item["name"],
                          order=_dataset_order(item["data"])) for item in datasets]
    plots = LayerEntry(id=PLOT_LAYER, kind="plots", name="数字小区", order=_plot_order(observation))
    if plots.order is None:
        return [plots, *entries]
    index = next((i for i, item in enumerate(entries) if (item.order or 0) < plots.order), len(entries))
    return [*entries[:index], plots, *entries[index:]]


def arrange_layers(
    ws: Workspace, observation_id: str, layer_ids: list[str], *, run_id: str | None = None,
) -> list[LayerEntry]:
    """Save an observation's complete layer order, TOP TO BOTTOM; ``plots`` is the plot layer.

    Only display order changes: no pixels, geometries or plot records are touched.
    """
    with ws.session() as session:
        observation = session.get(Entity, observation_id)
        if observation is None or observation.deleted_at or observation.kind != "observation":
            raise UserError("观测不存在或已删除", "not_found", 404)
        rows = [row for row in _rows(session, "dataset", observation_id)
                if row.data.get("kind") not in UNLISTED_DATASETS]
        _require_permutation(layer_ids, {row.id for row in rows} | {PLOT_LAYER},
                             "图层顺序须包含该观测的全部图层与数字小区且不能重复")
        by_id = {row.id: row for row in rows}
        stamp = now()
        for index, identifier in enumerate(layer_ids):
            order = len(layer_ids) - index
            if identifier == PLOT_LAYER:
                if observation.data.get("plot_layer_order") != order:
                    observation.data = observation.data | {"plot_layer_order": order}
                continue
            row = by_id[identifier]
            style = row.data.get("style") or {}
            if style.get("order") != order:
                row.data = row.data | {"style": style | {"order": order}}
                row.updated_at = stamp
        ws.audit(session, "layer.order", observation_id, {"layer_ids": layer_ids, "run_id": run_id})
        session.add(RunEvent(run_id=run_id, data={
            "schema_version": 1, "at": stamp, "type": "domain.changed", "run_id": run_id,
            "workspace_id": ws.binding()["workspace_id"],
            "payload": {"run_id": run_id, "operation": "layer.order",
                        "observation_id": observation_id, "layer_ids": layer_ids},
        }))
    return layer_order(ws, observation_id)
