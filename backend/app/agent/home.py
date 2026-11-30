"""Agentic home: conversations without an open project.

The home workspace is a private SQLite workspace in the user configuration directory. It holds
home conversations, events and attachments with the same schema as a project, but it is never
added to the recent-project list and has no experiments or plot data. API requests under
/api/v1/agent are routed to the project runtime when a project is open, otherwise to the home
runtime.
"""

from __future__ import annotations

import sqlite3
from contextvars import ContextVar
from pathlib import Path

from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..core import Settings, sqlite_readonly_uri
from ..db import Workspace

HOME_NAME = "个人助理"
# Set per request from the `X-Agent-Scope` header (`home`/`bot` or `modelops`): global Bot
# conversations stay reachable while a project is open.
REQUEST_SCOPE: ContextVar[str | None] = ContextVar("agent_request_scope", default=None)


class HomeWorkspace(Workspace):
    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.home_path = settings.directory / "agentic-home"

    def ensure(self) -> "HomeWorkspace":
        with self.lock:
            if self.path is not None:
                return self
            existing = (self.home_path / "yzpt.db").is_file()
            self.home_path.mkdir(parents=True, exist_ok=True)
            self.connect(self.home_path)
            self.migrate(existing=existing)
            if not self.list("project"):
                self.add("project", {"name": HOME_NAME, "code": "HOME", "home": True})
            for name in ("attachments", "results"):
                (self.home_path / name).mkdir(exist_ok=True)
            if existing:
                self.reconcile_interrupted()
            return self


def recent_projects(settings: Settings, limit: int = 10) -> list[dict]:
    """Recent projects with names read from each database in read-only mode."""
    result = []
    for path in settings.read().get("recent", [])[:limit]:
        database = Path(path) / "yzpt.db"
        entry = {"path": str(path), "available": database.is_file(), "name": Path(path).name}
        if entry["available"]:
            try:
                with sqlite3.connect(sqlite_readonly_uri(database), uri=True) as connection:
                    row = connection.execute(
                        "SELECT id, name FROM entity WHERE kind='project' AND deleted_at IS NULL LIMIT 1",
                    ).fetchone()
                    counts = connection.execute(
                        "SELECT kind, COUNT(*) FROM entity WHERE kind IN ('experiment','observation')"
                        " AND deleted_at IS NULL GROUP BY kind",
                    ).fetchall()
                if row:
                    entry["id"], entry["name"] = row
                entry |= {f"{kind}_count": count for kind, count in counts}
            except sqlite3.DatabaseError:
                entry["available"] = False
        result.append(entry)
    return result


HOME_INSTRUCTIONS = """No project is open. You are on the Agentic home page.
You can answer general questions, inspect attached files, use memory, and help the user choose a
project. You can create DOCX/XLSX/PDF with office_documents without opening a project.
Project data, plots, imagery Jobs and Proposals are unavailable until a project is open.
Workspace file tools here only access this conversation workspace. Never pass recent project paths
to those tools. If the task needs project data, use open_project when asked to enter that project,
or ask the user to choose/open the project and continue in its conversation.
Use list_recent_projects to see recent projects and get_project to read one project's metadata.
create_project makes a new empty project (ask the user for the name and 6-digit region code) and
opens it; open_project opens an existing one; delete_project removes one after the user confirms
its exact name. The application opens a requested project when your answer finishes, so say it
"will open", never that it is already open. To let the user choose among several projects, call
render_ui with a program of EntityLink("project", <project path>, <project name>) buttons.
Editing a project's name, owner or description requires the project to be open first."""


def home_tools(settings: Settings) -> FunctionToolset:
    tools = FunctionToolset()

    @tools.tool
    def list_recent_projects(ctx: RunContext) -> list[dict]:
        """List recently opened projects (name, path, experiment and observation counts)."""
        ctx.deps.check_binding()
        return recent_projects(settings)

    return tools


class ActiveRuntime:
    """Delegates to the project runtime while a project is open, else to the home runtime.

    `X-Agent-Scope: modelops` selects the global model-workshop runtime regardless of the project.
    """

    def __init__(self, project, home, modelops=None, delegations=None):
        object.__setattr__(self, "_project", project)
        object.__setattr__(self, "_home", home)
        object.__setattr__(self, "_modelops", modelops)
        object.__setattr__(self, "_delegations", delegations)

    def current(self):
        scope = REQUEST_SCOPE.get()
        if scope == "modelops" and self._modelops is not None:
            self._modelops.ws.ensure()
            return self._modelops
        if scope not in ("home", "bot") and self._project.ws.path is not None:
            if self._delegations is not None:
                mounted = self._delegations.find_mounted(self._project.ws.path)
                if mounted is not None:
                    return mounted.runtime
            return self._project
        self._home.ws.ensure()
        return self._home

    def owner_scope(self, run_id: str | None, session_id: str | None) -> str | None:
        """Scope of the runtime that holds a run or conversation addressed without a header.

        Runs created outside the renderer (supervised repair resumes, approval successors) can be
        addressed before the renderer has tagged them; their records stay authoritative.
        """
        if not (run_id or session_id):
            return None
        project = self._project.ws.path is not None
        default = self._project if project else self._home
        if not project:
            self._home.ws.ensure()
        if default.repository.owns(run_id, session_id):
            return None
        if self._modelops is not None:
            self._modelops.ws.ensure()
            if self._modelops.repository.owns(run_id, session_id):
                return "modelops"
        if project:
            self._home.ws.ensure()
            if self._home.repository.owns(run_id, session_id):
                return "home"
        return None

    def __getattr__(self, name):
        return getattr(self.current(), name)

    def __setattr__(self, name, value):
        setattr(self.current(), name, value)
