"""Read-time conversion of stored A2UI v1.0 surfaces into OpenUI programs (D-69).

Runs recorded before the OpenUI migration keep their A2UI component maps in ``a2ui_surfaces``
and their AG-UI logs carry ``activityType: a2ui`` snapshots. Neither is rewritten: both are
converted whenever they are read or replayed. Data bindings are resolved against the stored
data model, templates are expanded, and anything the library cannot express is left out.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .openui import SurfaceView
from .openui_lang import Expr, OpenUiInvalid, ProgramBuilder, call, parse_program

MAX_DEPTH = 24
_FORMAT = re.compile(r"\$\{([^}]+)\}")


def _pointer(model: Any, pointer: str) -> Any:
    if pointer in ("", "/"):
        return model
    node = model
    for raw in pointer.lstrip("/").split("/"):
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list) and part.isdigit():
            node = node[int(part)] if int(part) < len(node) else None
        elif isinstance(node, dict):
            node = node.get(part)
        else:
            return None
    return node


class _Converter:
    def __init__(self, surface: dict):
        self.components: dict[str, dict] = surface.get("components") or {}
        self.model = surface.get("data_model") or {}
        self.program = ProgramBuilder()

    def absolute(self, path: str, base: str) -> str:
        return path if path.startswith("/") else f"{base.rstrip('/')}/{path}"

    def value(self, value: Any, base: str) -> Any:
        if isinstance(value, list):
            return [self.value(item, base) for item in value]
        if not isinstance(value, dict):
            return value
        if isinstance(value.get("@path"), str):
            return _pointer(self.model, self.absolute(value["@path"], base))
        if isinstance(value.get("@call"), str):
            args = {key: self.value(item, base) for key, item in (value.get("args") or {}).items()}
            if value["@call"] == "formatString":
                template = str(args.get("value") or args.get("template") or "")
                return _FORMAT.sub(lambda match: str(_pointer(self.model, self.absolute(match.group(1), base)) or ""),
                                   template)
            if value["@call"] in ("formatNumber", "formatDate", "pluralize"):
                return args.get("value")
            return None
        return {key: self.value(item, base) for key, item in value.items()}

    def text(self, value: Any, base: str) -> str:
        resolved = self.value(value, base)
        return "" if resolved is None else str(resolved)

    def children(self, node: dict, base: str, depth: int) -> list[Expr]:
        value = node.get("children")
        result: list[Expr] = []
        if isinstance(value, list):
            for child in value:
                result.append(self.node(str(child), base, depth))
        elif isinstance(value, dict) and isinstance(value.get("componentId"), str):
            path = self.absolute(str(value.get("path", "")), base)
            items = _pointer(self.model, path)
            for index in range(len(items) if isinstance(items, list) else 0):
                result.append(self.node(value["componentId"], f"{path}/{index}", depth))
        return [item for item in result if item is not None][:200]

    def node(self, identifier: str, base: str = "", depth: int = 0) -> Expr | None:
        node = self.components.get(identifier)
        if node is None or depth > MAX_DEPTH:
            return None
        kind, depth = node.get("component"), depth + 1
        v = lambda key: self.value(node.get(key), base)  # noqa: E731
        t = lambda key: self.text(node.get(key), base) or None  # noqa: E731
        if kind == "Text":
            variant = node.get("variant") if node.get("variant") in ("body", "caption", "title", "heading") else None
            return call("Text", self.text(node.get("text"), base), variant)
        if kind == "Badge":
            return call("Badge", self.text(node.get("text"), base), node.get("tone") if node.get("tone") in (
                "neutral", "success", "warning", "danger") else None)
        if kind == "Metric":
            value = v("value")
            return call("Metric", self.text(node.get("label"), base),
                        value if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value or ""),
                        t("unit"), node.get("tone") if node.get("tone") in ("neutral", "success", "warning", "danger") else None)
        if kind in ("Row", "Column", "List"):
            row = kind == "Row" or (kind == "List" and node.get("direction") == "horizontal")
            return call("Stack", self.children(node, base, depth), "row" if row else None)
        if kind == "Card":
            child = self.node(str(node.get("child")), base, depth)
            return call("Card", [child] if child else [])
        if kind == "Tabs":
            tabs = []
            for tab in node.get("tabs") or []:
                if isinstance(tab, dict):
                    child = self.node(str(tab.get("child")), base, depth)
                    tabs.append(call("Tab", self.text(tab.get("title"), base), [child] if child else []))
            return call("Tabs", tabs)
        if kind == "Modal":
            trigger = self.components.get(str(node.get("trigger"))) or {}
            label = self.text(trigger.get("text"), base) or "打开"
            content = self.node(str(node.get("content")), base, depth)
            return call("Dialog", label, [content] if content else [])
        if kind == "Divider":
            return call("Divider")
        if kind == "Button":
            child = self.components.get(str(node.get("child"))) or {}
            label = self.text(node.get("text"), base) or self.text(child.get("text"), base) or "确定"
            event = (node.get("action") or {}).get("event") or {}
            context = self.value(event.get("context") or {}, base)
            context = {"action": event.get("name"), **(context if isinstance(context, dict) else {})}
            variant = node.get("variant") if node.get("variant") in ("default", "primary", "borderless") else None
            context_text = json.dumps(context, ensure_ascii=False, default=str)[:2000]
            return call("Button", label, call("@ToAssistant", label, context_text), variant)
        if kind == "TextField":
            variant = {"longText": "long", "number": "number"}.get(str(node.get("variant")))
            value = v("value")
            return call("TextField", self.field_name(node), self.text(node.get("label"), base), t("placeholder"),
                        variant, None, value if isinstance(value, (str, int, float)) and not isinstance(value, bool) else None)
        if kind == "CheckBox":
            return call("Checkbox", self.field_name(node), self.text(node.get("label"), base), bool(v("value")))
        if kind == "ChoicePicker":
            options = [call("Option", str(item.get("value", "")), str(item.get("label", "")))
                       if isinstance(item, dict) else call("Option", str(item), str(item))
                       for item in (v("options") or [])]
            value = v("value")
            return call("Choice", self.field_name(node), self.text(node.get("label"), base), options,
                        node.get("variant") == "multipleSelection",
                        [str(item) for item in value] if isinstance(value, list) else None)
        if kind == "Slider":
            value = v("value")
            return call("Slider", self.field_name(node), self.text(node.get("label"), base),
                        float(v("min") or 0), float(v("max") or 100), None,
                        float(value) if isinstance(value, (int, float)) else None)
        if kind == "DateTimeInput":
            variant = "datetime" if node.get("enableTime") and node.get("enableDate") is not False else (
                "time" if node.get("enableTime") else "date")
            return call("DateInput", self.field_name(node), self.text(node.get("label"), base), variant, t("value"))
        if kind == "Image":
            return call("Image", self.text(node.get("url"), base), self.text(node.get("description"), base))
        if kind == "DataTable":
            columns = [item for item in (v("columns") or []) if isinstance(item, dict)][:24]
            rows = [item for item in (v("rows") or []) if isinstance(item, dict)][:500]
            cols = [call("Col", str(item.get("label") or item.get("key") or ""), item.get("unit") or None,
                         "link" if item.get("format") == "link" else None) for item in columns]
            cells = [[_cell(row.get(str(item.get("key")))) for item in columns] for row in rows]
            return call("Table", cols, cells, t("caption"))
        if kind == "BarChart":
            data = [item for item in (v("data") or []) if isinstance(item, dict)][:60]
            label_key, value_key = str(node.get("labelKey") or "label"), str(node.get("valueKey") or "value")
            values = [_number(item.get(value_key)) for item in data]
            return call("BarChart", [str(item.get(label_key, "")) for item in data], values,
                        t("unit"), t("caption"), _number(v("max")) or None)
        if kind == "EntityLink":
            return call("EntityLink", node.get("entityType"), self.text(node.get("entityId"), base),
                        self.text(node.get("label"), base) or "打开", t("workspaceId"))
        if kind == "ClassicLink":
            return call("ClassicLink", node.get("page"), self.text(node.get("workspaceId"), base),
                        self.text(node.get("label"), base) or "在 Classic 中打开",
                        t("experimentId"), t("observationId"), t("datasetId"))
        if kind == "ClassicResultLink":
            return call("ClassicResultLink", node.get("entityType"), self.text(node.get("entityId"), base),
                        self.text(node.get("workspaceId"), base), self.text(node.get("label"), base) or "查看结果")
        return None

    @staticmethod
    def field_name(node: dict) -> str:
        value = node.get("value")
        if isinstance(value, dict) and isinstance(value.get("@path"), str):
            return value["@path"].strip("/").replace("/", ".") or str(node.get("id"))
        return str(node.get("id"))

    def convert(self) -> str:
        root = self.node("root")
        if root is None:
            return 'root = Stack([])'
        if not root.text.startswith("Stack("):
            root = call("Stack", [root])
        return self.program.build(root)


def _cell(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)) or (isinstance(value, (int, float)) and value == value):
        return value
    return str(value)


def _number(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number == number and abs(number) != float("inf") else 0.0


def legacy_program(surface: dict) -> tuple[str, list[str]]:
    program = _Converter(surface).convert()
    try:
        parsed = parse_program(program)
    except OpenUiInvalid:
        # Keep whatever the library can express rather than failing the whole conversation.
        return "root = Stack([])", []
    return parsed.source, parsed.actions


def legacy_surface(value: dict) -> SurfaceView:
    program, actions = legacy_program(value)
    return SurfaceView(
        surface_id=value["surface_id"], run_id=value["run_id"], conversation_id=value.get("conversation_id", ""),
        title=value.get("title"), program=program, actions=actions, deleted=bool(value.get("deleted")),
        version=int(value.get("version") or 1), updated_at=value.get("updated_at") or "",
        submitted=value.get("submitted") or [], legacy=True,
    )


def legacy_activity(event: dict) -> dict | None:
    """Convert a replayed A2UI activity snapshot; transient drafts of finished calls are dropped."""
    from .openui import activity_event

    if event.get("activityType") != "a2ui":
        return None
    content = event.get("content") or {}
    try:
        surface = legacy_surface(content | {"conversation_id": content.get("conversation_id", "")})
    except (KeyError, TypeError, ValueError):
        return None
    return activity_event(surface)
