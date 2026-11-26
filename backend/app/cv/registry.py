"""Process-wide handles to the model workshop, set once by the application factory.

The project Agent's bridge tools and MCP adapters reach the workshop through here; the CV
Agent itself receives the workshop workspace and Jobs as its run dependencies.
"""

from __future__ import annotations

from ..core import UserError

_state: dict = {}


def configure(workspace, jobs, settings) -> None:
    _state.update(workspace=workspace, jobs=jobs, settings=settings)


def workshop():
    if "workspace" not in _state:
        raise UserError("模型工坊不可用", "modelops_unavailable", 503)
    return _state["workspace"].ensure(), _state["jobs"]


def settings():
    if "settings" not in _state:
        raise UserError("模型工坊不可用", "modelops_unavailable", 503)
    return _state["settings"]
