"""Deterministic raster presentation independent of worker completion order."""
from __future__ import annotations

from ..core import UserError


def raster_role(data: dict) -> str:
    metadata = data.get("meta", {})
    if metadata.get("data_role"):
        return metadata["data_role"]
    roles = {band.get("role") for band in metadata.get("bands", []) if isinstance(band, dict)}
    if {"red", "green", "blue"}.issubset(roles):
        return "rgb"
    return ""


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
