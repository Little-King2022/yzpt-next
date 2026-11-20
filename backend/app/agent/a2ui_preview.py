"""Project streamed arguments of trusted presentation tools into read-only A2UI drafts."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_core import from_json

from .a2ui import (
    MAX_BYTES,
    ResultColumns,
    ResultRow,
    ResultSection,
    _result_list,
    result_section_components,
    result_table_components,
)
from .public_identifiers import hide_internal_identifiers

DRAFT_ACTIVITY = "a2ui-draft"
TOOL_SURFACES = {
    "show_result_table": "result-table",
    "show_result_sections": "result-sections",
    "render_ui": None,
}
COLUMNS = TypeAdapter(ResultColumns)
PreviewItem = TypeVar("PreviewItem", bound=BaseModel)


@dataclass
class Draft:
    tool: str
    hide_ids: bool = False
    arguments: str = ""
    overflow: bool = False
    last_parse: float = 0
    title: str | None = None
    components: list[dict] = field(default_factory=list)
    version: int = 0

    def update(self) -> bool:
        try:
            args = from_json(self.arguments, allow_partial=True, allow_inf_nan=False)
        except ValueError:
            return False
        if not isinstance(args, dict):
            return False
        title_value = args.get("title")
        title = title_value[:80] if isinstance(title_value, str) and title_value.strip() else None
        if title and self.hide_ids:
            title = hide_internal_identifiers(title)
        components = self.components
        if self.tool == "show_result_table" and "columns" in args:
            try:
                columns = COLUMNS.validate_python(args["columns"])
            except ValidationError:
                return False
            rows = _items(args.get("rows"), ResultRow, 40)
            components = result_table_components(
                columns, [row for row in rows if len(row.cells) == len(columns)], sources=False, hide_ids=self.hide_ids,
            )
        elif self.tool == "show_result_sections" and "sections" in args:
            components = result_section_components(_items(args["sections"], ResultSection, 12), hide_ids=self.hide_ids)
        if title == self.title and components == self.components:
            return False
        self.title, self.components = title, components
        self.version += 1
        return True


def _items(value: Any, model: type[PreviewItem], limit: int) -> list[PreviewItem]:
    value = _result_list(value)
    if not isinstance(value, list):
        return []
    items: list[PreviewItem] = []
    for item in value[:limit]:
        try:
            if model is ResultRow and isinstance(item, dict) and "cells" in item:
                item = {"cells": item["cells"]}
            items.append(model.model_validate(item))
        except ValidationError:
            continue
    return items


class SurfaceDrafts:
    """Emit previews only when visible content changes, never execute partial calls."""

    def __init__(self, run_id: str, *, hide_ids: bool = False):
        self.run_id = run_id
        self.hide_ids = hide_ids
        self.calls: dict[str, Draft] = {}

    def event(self, event: dict) -> dict | None:
        kind = event["type"]
        call_id = event.get("toolCallId")
        if kind == "TOOL_CALL_START" and event.get("toolCallName") in TOOL_SURFACES:
            draft = Draft(event["toolCallName"], hide_ids=self.hide_ids)
            self.calls[call_id] = draft
        elif kind in ("TOOL_CALL_ARGS", "TOOL_CALL_END") and call_id in self.calls:
            draft = self.calls[call_id]
            if draft.tool == "render_ui" or draft.overflow:
                return None
            delta = event.get("delta", "")
            if len(draft.arguments) + len(delta) > MAX_BYTES:
                draft.arguments = ""
                draft.overflow = True
                return None
            draft.arguments += delta
            current = time.monotonic()
            if kind != "TOOL_CALL_END" and current - draft.last_parse < 0.06:
                return None
            draft.last_parse = current
            if not draft.update():
                return None
        else:
            if kind == "TOOL_CALL_RESULT":
                self.calls.pop(call_id, None)
            elif kind in ("RUN_ERROR", "RUN_FINISHED"):
                self.calls.clear()
            return None
        return {
            "type": "ACTIVITY_SNAPSHOT",
            "messageId": f"a2ui-draft:{call_id}",
            "activityType": DRAFT_ACTIVITY,
            "content": {
                "run_id": self.run_id, "surface_id": f"draft:{call_id}",
                "tool_call_id": call_id, "target_surface_id": TOOL_SURFACES[draft.tool],
                "title": draft.title, "version": draft.version,
                "components": {item["id"]: item for item in draft.components},
                "data_model": {}, "actions": [], "deleted": False,
            },
        }
