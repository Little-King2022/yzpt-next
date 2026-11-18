"""Structured @ references to domain entities, resolved against saved records.

The composer sends ``{type, id}`` pairs; the server re-reads each entity so the model receives
authoritative labels and stable identifiers instead of free-text names. New entity types are added
by extending ``REFERENCE_KINDS`` and ``_describe``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select

from ..core import UserError
from ..db import Entity, Plot, Workspace

ReferenceType = Literal[
    "experiment", "observation", "dataset", "field", "plot", "sensor", "attachment", "artifact",
    "analysis", "report", "recipe", "job", "measurement", "pointcloud_result", "raster_regression",
    "selection_set", "plot_comparison", "measurement_batch", "trial_plot", "material",
]
REFERENCE_KINDS: dict[str, str] = {
    "experiment": "experiment", "observation": "observation", "dataset": "dataset",
    "field": "field", "sensor": "sensor", "attachment": "agent_attachment", "artifact": "artifact",
    "analysis": "analysis", "report": "report", "recipe": "phenotype_recipe", "job": "job",
    "measurement": "trait_measurement", "pointcloud_result": "pointcloud_result",
    "raster_regression": "raster_regression",
    "selection_set": "selection_set", "plot_comparison": "plot_comparison", "measurement_batch": "measurement_batch",
}
TRIAL_REFERENCE_KINDS = {"trial_plot", "material"}


class EntityReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: ReferenceType
    id: str = Field(min_length=1, max_length=128)
    experiment_id: str | None = None


class ReferenceView(BaseModel):
    type: ReferenceType
    id: str
    label: str
    detail: str = ""
    parent_id: str | None = None
    parent_label: str | None = None


def trial_references(ws: Workspace, kind: str) -> list[ReferenceView]:
    from ..services.trial_design import latest

    results = []
    for experiment in ws.list("experiment"):
        parent = {"parent_id": experiment["id"], "parent_label": experiment["name"]}
        if kind == "trial_plot":
            layout = latest(ws, "trial_layout", experiment["id"])
            for plot in (layout or {}).get("data", {}).get("plots", []):
                results.append(ReferenceView(type=kind, id=plot["uid"], label=plot["code"],
                                             detail=plot.get("field_code") or "", **parent))
        else:
            assignment = latest(ws, "trial_assignment", experiment["id"])
            records = {row["material_id"]: row for row in
                       (assignment or {}).get("data", {}).get("records", [])}
            for identifier, material in records.items():
                external = material["raw"]["material_id"]
                results.append(ReferenceView(type=kind, id=identifier,
                                             label=material["material_name"] or external,
                                             detail=external, **parent))
    return results


def resolve_trial_reference(ws: Workspace, kind: str, identifier: str,
                            experiment_id: str | None = None) -> ReferenceView:
    matches = [row for row in trial_references(ws, kind) if row.id == identifier
               and (not experiment_id or row.parent_id == experiment_id)]
    if len(matches) > 1:
        raise UserError("该材料用于多个试验，请先选择试验", "ambiguous_material", 409)
    if not matches:
        raise UserError("引用的试验小区或材料不存在", "reference_not_found", 404)
    return matches[0]


def _describe(ws: Workspace, kind: str, row: dict, names: dict[str, str]) -> ReferenceView:
    data = row.get("data", {})
    parent = row.get("parent_id")
    detail = ""
    if kind == "observation":
        detail = " · ".join(item for item in (data.get("observed_at") or "", row.get("code", "")) if item)
    elif kind == "dataset":
        detail = " · ".join(str(item) for item in (data.get("kind"), data.get("crs")) if item)
    elif kind in ("experiment", "field"):
        detail = row.get("code", "")
    elif kind == "sensor":
        detail = data.get("model") or data.get("kind") or ""
    elif kind == "attachment":
        detail = data.get("summary") or data.get("kind", "")
        parent = None
    elif kind == "artifact":
        detail = data.get("kind", "")
        parent = None
    elif kind == "measurement":
        detail = " · ".join(item for item in (data.get("plot_code"), data.get("observed_at")) if item)
    return ReferenceView(
        type=kind, id=row["id"], label=row.get("name") or data.get("name") or row.get("code") or row["id"],
        detail=detail, parent_id=parent, parent_label=names.get(parent or ""),
    )


def search_references(ws: Workspace, query: str = "", types: list[str] | None = None,
                      limit: int = 30) -> list[ReferenceView]:
    query = query.strip().lower()
    wanted = [item for item in (types or list(REFERENCE_KINDS) + ["plot", "material", "trial_plot"])
              if item in REFERENCE_KINDS or item in TRIAL_REFERENCE_KINDS or item == "plot"]
    limit = max(1, min(limit, 100))
    names = {row["id"]: row["name"] for kind in ("experiment", "observation")
             for row in ws.list(kind)}
    results: list[ReferenceView] = []
    for kind in wanted:
        if kind == "plot":
            continue
        if kind in TRIAL_REFERENCE_KINDS:
            if query:
                results.extend(row for row in trial_references(ws, kind) if query in (
                    f"{row.label} {row.detail} {row.id}".lower()))
            continue
        if kind == "measurement":
            if not query:
                continue
            with ws.session() as session:
                matches = session.scalars(select(Entity).where(
                    Entity.kind == "trait_measurement", Entity.deleted_at.is_(None),
                    or_(Entity.id == query, Entity.name.ilike(f"%{query}%"),
                        Entity.data["plot_code"].as_string().ilike(f"%{query}%")),
                ).order_by(Entity.created_at.desc()).limit(limit)).all()
                rows = [ws.serialize(row) for row in reversed(matches)]
        else:
            rows = ws.list(REFERENCE_KINDS[kind])
        for row in reversed(rows):
            view = _describe(ws, kind, row, names)
            haystack = " ".join((view.label, view.detail, view.parent_label or "",
                                 row.get("code", ""), view.id)).lower()
            if not query or query in haystack:
                results.append(view)
    if "plot" in wanted and query:
        with ws.session() as session:
            rows = session.execute(select(Plot.id, Plot.plot_code, Plot.observation_id, Plot.data).where(
                or_(Plot.plot_code.ilike(f"%{query}%"), Plot.id == query),
            ).limit(limit)).all()
        for identifier, code, observation_id, data in rows:
            name = (data or {}).get("name") or code
            results.append(ReferenceView(type="plot", id=identifier, label=code, detail=name if name != code else "",
                                         parent_id=observation_id, parent_label=names.get(observation_id)))
    order = {kind: index for index, kind in enumerate(wanted)}
    exact = [item for item in results if item.label.lower() == query]
    rest = sorted((item for item in results if item not in exact), key=lambda item: order.get(item.type, 99))
    return (exact + rest)[:limit]


def resolve_references(ws: Workspace, references: list[EntityReference]) -> list[dict]:
    """Validate and expand references; unknown or deleted entities are rejected explicitly."""
    names = {row["id"]: row["name"] for kind in ("experiment", "observation") for row in ws.list(kind)}
    resolved: list[dict] = []
    seen: set[tuple[str, str, str | None]] = set()
    for reference in references:
        key = (reference.type, reference.id, reference.experiment_id)
        if key in seen:
            continue
        seen.add(key)
        if reference.type == "plot":
            with ws.session() as session:
                plot = session.get(Plot, reference.id)
                if plot is None:
                    raise UserError("引用的小区不存在", "reference_not_found", 404)
                observation = session.get(Entity, plot.observation_id)
                if observation is None or observation.deleted_at:
                    raise UserError("引用的小区所属观测已删除", "reference_not_found", 404)
                view = ReferenceView(type="plot", id=plot.id, label=plot.plot_code,
                                     detail=(plot.data or {}).get("name") or "",
                                     parent_id=plot.observation_id,
                                     parent_label=names.get(plot.observation_id))
        elif reference.type in TRIAL_REFERENCE_KINDS:
            view = resolve_trial_reference(ws, reference.type, reference.id, reference.experiment_id)
        else:
            try:
                row = ws.get(REFERENCE_KINDS[reference.type], reference.id)
            except UserError as error:
                raise UserError("引用的对象不存在或已删除", "reference_not_found", 404) from error
            view = _describe(ws, reference.type, row, names)
        resolved.append(view.model_dump())
    return resolved


def reference_block(references: list[dict], attachments: list[dict]) -> str:
    """Structured context appended to the user's message for the model."""
    import json

    parts = []
    if references:
        parts.append("<references>\n" + json.dumps(references, ensure_ascii=False) + "\n</references>")
    if attachments:
        parts.append("<attachments>\n" + json.dumps(attachments, ensure_ascii=False) + "\n</attachments>")
    if not parts:
        return ""
    return ("\n\n" + "\n".join(parts) + "\nThese are explicit user references with stable IDs. "
            "Attachments are not loaded; inspect them with attachment tools only if needed.")


def bound_observation(references: list[dict]) -> str | None:
    observations = {item["id"] for item in references if item["type"] == "observation"}
    return next(iter(observations)) if len(observations) == 1 else None
