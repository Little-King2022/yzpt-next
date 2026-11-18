"""Deterministic raster presentation independent of worker completion order."""
from __future__ import annotations

from collections import defaultdict
from typing import Annotated

from pydantic import Field

from ..core import UserError, now
from ..db import Entity, RunEvent, Workspace
from ..schemas import StrictModel


class RasterRename(StrictModel):
    observation_id: Annotated[str, Field(min_length=1)]
    dataset_id: Annotated[str, Field(min_length=1)]
    expected_revision: Annotated[str, Field(min_length=1)]
    name: Annotated[str, Field(min_length=1, max_length=200)]


class RasterRenameRequest(StrictModel):
    changes: list[RasterRename] = Field(min_length=1, max_length=50)


class RasterRenameResult(StrictModel):
    observation_id: str
    dataset_id: str
    previous_name: str
    name: str
    revision: str
    changed: bool


def raster_role(data: dict) -> str:
    metadata = data.get("meta", {})
    if metadata.get("data_role"):
        return metadata["data_role"]
    roles = {band.get("role") for band in metadata.get("bands", []) if isinstance(band, dict)}
    if {"red", "green", "blue"}.issubset(roles):
        return "rgb"
    return ""


def rename_rasters(
    ws: Workspace, request: RasterRenameRequest, *, run_id: str,
) -> list[RasterRenameResult]:
    """Save a batch of display names atomically and invalidate the affected observations."""
    if len({item.dataset_id for item in request.changes}) != len(request.changes):
        raise UserError("同一影像在一批重命名中只能出现一次", "duplicate_dataset")
    results = []
    affected: dict[str, list[str]] = defaultdict(list)
    with ws.session() as session:
        for item in request.changes:
            row = session.get(Entity, item.dataset_id)
            if row is None or row.deleted_at or row.kind != "dataset" or row.data.get("kind") != "raster":
                raise UserError(f"影像 {item.dataset_id} 不存在、已删除或不是栅格", "raster_not_found", 404)
            if row.parent_id != item.observation_id:
                raise UserError(f"影像 {item.dataset_id} 不属于指定观测", "observation_mismatch", 409)
            previous_name = row.name
            changed = previous_name != item.name
            if changed:
                if row.updated_at != item.expected_revision:
                    raise UserError(f"影像 {item.dataset_id} 已更新，整批未保存", "revision_conflict", 409)
                row.name = item.name
                row.data = row.data | {"name": item.name}
                row.updated_at = now()
                ws.audit(session, "dataset.rename", row.id, {
                    "observation_id": item.observation_id, "run_id": run_id,
                    "previous_name": previous_name, "name": item.name,
                })
                affected[item.observation_id].append(row.id)
            results.append(RasterRenameResult(
                observation_id=item.observation_id, dataset_id=row.id, previous_name=previous_name,
                name=row.name, revision=row.updated_at, changed=changed,
            ))
        workspace_id = ws.binding()["workspace_id"] if affected else None
        for observation_id, dataset_ids in affected.items():
            session.add(RunEvent(run_id=run_id, data={
                "schema_version": 1, "at": now(), "type": "domain.changed",
                "run_id": run_id, "workspace_id": workspace_id,
                "payload": {"run_id": run_id, "operation": "dataset.rename",
                            "observation_id": observation_id, "dataset_ids": dataset_ids},
            }))
    return results


def preview_dataset(items: list[dict]) -> str | None:
    rasters = [item for item in items if item["data"].get("kind") == "raster"
               and item["data"].get("thumbnail_rel")]
    def rank(item):
        data = item["data"]
        role = raster_role(data)
        priority = 2 if role == "rgb" else (1 if not role and data.get("meta", {}).get("count", 0) >= 3 else 0)
        return priority, data.get("style", {}).get("order", 0)
    return max(rasters, key=rank)["id"] if rasters else None


def initial_layer_order(existing: list[dict], dataset: dict, observation_id: str) -> int:
    rasters = [item["data"] for item in existing if item["parent_id"] == observation_id
               and item["data"].get("kind") == "raster"]
    orders = [data.get("style", {}).get("order", 0) for data in rasters]
    if dataset.get("kind") == "raster" and raster_role(dataset) == "dsm":
        return min(orders, default=0) - 1
    return max(orders, default=-1) + 1


def arrange_raster_layers(ws, observation_id: str, dataset_ids: list[str], *, run_id: str | None = None) -> list[dict]:
    """Apply an explicit top-to-bottom order without changing pixel data or plot geometry."""
    with ws.session() as session:
        from ..core import now
        from ..db import Entity, RunEvent

        ws.get("observation", observation_id)
        records = [item for item in ws.list("dataset", observation_id)
                   if item["data"].get("kind") == "raster"]
        if len(dataset_ids) != len(set(dataset_ids)) or set(dataset_ids) != {item["id"] for item in records}:
            raise UserError("图层顺序须包含该观测的全部影像且不能重复", "invalid_layer_order", 409)
        for index, identifier in enumerate(dataset_ids):
            row = session.get(Entity, identifier)
            row.data = row.data | {"style": row.data.get("style", {}) | {"order": len(dataset_ids) - index}}
            row.updated_at = now()
            ws.audit(session, "dataset.order", identifier, {"observation_id": observation_id,
                                                           "order": len(dataset_ids) - index})
        session.add(RunEvent(run_id=run_id, data={
            "schema_version": 1, "at": now(), "type": "domain.changed",
            "run_id": run_id, "workspace_id": ws.binding()["workspace_id"],
            "payload": {"run_id": run_id, "observation_id": observation_id,
                        "operation": "dataset.order", "dataset_ids": dataset_ids},
        }))
    return [ws.get("dataset", identifier) for identifier in dataset_ids]
