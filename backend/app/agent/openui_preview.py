"""Project streamed presentation-tool arguments into read-only OpenUI drafts (D-69).

OpenUI Lang renders partial programs, so a streaming ``render_ui`` call previews its program
text as it arrives. Typed tools (result tables and sections) preview the program the server will
build from their partial arguments. Drafts never execute and are replaced by the published
surface or dropped when the call returns.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_core import from_json

from .openui import (
    ResultColumns,
    ResultRow,
    ResultSection,
    _result_list,
    result_sections_program,
    result_table_program,
)
from .openui_lang import MAX_BYTES
from .public_identifiers import hide_internal_identifiers

DRAFT_ACTIVITY = "openui-draft"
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
    call_id: str
    hide_ids: bool = False
    arguments: str = ""
    overflow: bool = False
    last_parse: float = 0
    title: str | None = None
    program: str = ""
    target: str | None = None
    version: int = 0

    def update(self) -> bool:
        try:
            args = from_json(self.arguments, allow_partial=True, allow_inf_nan=False)
        except ValueError:
            return False
        if not isinstance(args, dict):
            return False
        if self.tool == "render_ui" and isinstance(args.get("request"), dict):
            args = args["request"]
        title_value = args.get("title")
        title = title_value[:80] if isinstance(title_value, str) and title_value.strip() else None
        if title and self.hide_ids:
            title = hide_internal_identifiers(title)
        program, target = self.program, TOOL_SURFACES[self.tool]
        if self.tool == "render_ui":
            program = args.get("program") if isinstance(args.get("program"), str) else program
            surface_id = args.get("surface_id")
            target = surface_id if isinstance(surface_id, str) and surface_id else "ui-" + self.call_id[:61]
        elif self.tool == "show_result_table" and "columns" in args:
            try:
                columns = COLUMNS.validate_python(args["columns"])
            except ValidationError:
                return False
            rows = _items(args.get("rows"), ResultRow, 40)
            program = result_table_program(
                columns, [row for row in rows if len(row.cells) == len(columns)], sources=False, hide_ids=self.hide_ids,
            )
        elif self.tool == "show_result_sections" and "sections" in args:
            program = result_sections_program(_items(args["sections"], ResultSection, 12), hide_ids=self.hide_ids)
        if (title, program, target) == (self.title, self.program, self.target):
            return False
        self.title, self.program, self.target = title, program, target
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
            self.calls[call_id] = Draft(event["toolCallName"], str(call_id), hide_ids=self.hide_ids)
            return None
        if kind in ("TOOL_CALL_ARGS", "TOOL_CALL_END") and call_id in self.calls:
            draft = self.calls[call_id]
            if draft.overflow:
                return None
            delta = event.get("delta", "")
            if len(draft.arguments) + len(delta) > MAX_BYTES * 2:
                draft.arguments = ""
                draft.overflow = True
                return None
            draft.arguments += delta
            current = time.monotonic()
            if kind != "TOOL_CALL_END" and current - draft.last_parse < 0.06:
                return None
            draft.last_parse = current
            if not draft.update() or not draft.program.strip():
                return None
            return {
                "type": "ACTIVITY_SNAPSHOT",
                "messageId": f"openui-draft:{call_id}",
                "activityType": DRAFT_ACTIVITY,
                "content": {
                    "run_id": self.run_id, "surface_id": f"draft:{call_id}",
                    "tool_call_id": call_id, "target_surface_id": draft.target,
                    "title": draft.title, "version": draft.version, "program": draft.program,
                    "actions": [], "deleted": False,
                },
            }
        if kind == "TOOL_CALL_RESULT":
            self.calls.pop(call_id, None)
        elif kind in ("RUN_ERROR", "RUN_FINISHED"):
            self.calls.clear()
        return None
