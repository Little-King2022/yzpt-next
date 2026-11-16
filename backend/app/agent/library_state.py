"""Project-scoped capability switches, separate from application MCP connections."""

from ..db import Workspace


def library_state(ws: Workspace) -> dict:
    rows = ws.list("agent_library")
    return rows[0]["data"] if rows else {}


def set_disabled(ws: Workspace, category: str, name: str, disabled: bool) -> None:
    with ws.lock:
        rows = ws.list("agent_library")
        state = rows[0]["data"] if rows else {}
        values = set(state.get(category, []))
        values.add(name) if disabled else values.discard(name)
        update = {category: sorted(values)}
        if rows:
            ws.update("agent_library", rows[0]["id"], update)
        else:
            ws.add("agent_library", update)
