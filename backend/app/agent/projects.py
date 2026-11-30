"""Project management tools for the Agent: get, create, edit and delete projects.

Creating or deleting a project never switches the open workspace itself: a running Agent is bound
to its workspace. Opening is requested with an AG-UI `project_open` activity; the desktop opens the
project once the run has finished. Editing applies to the open project only.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from .. import schemas as s
from ..core import Settings, UserError, same_file, sqlite_readonly_uri
from ..db import Workspace
from .home import RECENT_PROJECT_LIMIT, recent_projects

DEFAULT_ROOT_NAME = "YZPT Projects"
FORBIDDEN_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class ProjectInfo(BaseModel):
    path: str
    name: str
    code: str = ""
    region_code: str = ""
    owner: str = ""
    description: str = ""
    created_at: str = ""
    updated_at: str = ""
    experiment_count: int = 0
    observation_count: int = 0
    is_open: bool = False


def projects_root(settings: Settings) -> Path:
    configured = settings.read().get("projects_root")
    return Path(configured) if configured else Path.home() / DEFAULT_ROOT_NAME


def read_project(path: Path, *, open_path: Path | None = None) -> ProjectInfo:
    """Read project metadata from a project database in read-only mode."""
    database = path / "yzpt.db"
    if not database.is_file():
        raise UserError("该文件夹不是表型解析项目", "not_workspace", 404)
    try:
        with sqlite3.connect(sqlite_readonly_uri(database), uri=True) as connection:
            row = connection.execute(
                "SELECT name, code, data, created_at, updated_at FROM entity"
                " WHERE kind='project' AND deleted_at IS NULL LIMIT 1",
            ).fetchone()
            counts = dict(connection.execute(
                "SELECT kind, COUNT(*) FROM entity WHERE kind IN ('experiment','observation')"
                " AND deleted_at IS NULL GROUP BY kind",
            ).fetchall())
    except sqlite3.DatabaseError:
        raise UserError("项目数据库无法读取", "workspace_unreadable", 409) from None
    if row is None:
        raise UserError("该文件夹不是表型解析项目", "not_workspace", 404)
    data = json.loads(row[2]) if isinstance(row[2], str) else (row[2] or {})
    return ProjectInfo(
        path=str(path), name=row[0], code=row[1] or "", region_code=str(data.get("region_code", "")),
        owner=str(data.get("owner", "")), description=str(data.get("description", "")),
        created_at=row[3], updated_at=row[4],
        experiment_count=counts.get("experiment", 0), observation_count=counts.get("observation", 0),
        is_open=open_path is not None and same_file(path, open_path),
    )


def create_project_folder(
    settings: Settings, parent: Path, body: s.WorkspaceCreate, *, exact: bool = False,
) -> Path:
    """Create a project without changing the open workspace or the restored `last_workspace`.

    `parent` is the project folder itself when `exact` (it must be empty or absent); otherwise a
    free sub-folder named after the project is chosen inside it.
    """
    target = parent
    if not exact:
        clean = FORBIDDEN_NAME_CHARS.sub("_", body.name).strip(" .") or "project"
        target = parent / clean
        suffix = 2
        while target.exists() and (not target.is_dir() or any(target.iterdir())):
            target = parent / f"{clean}-{suffix}"
            suffix += 1
    with settings.lock:
        previous = settings.read().get("last_workspace")
        scratch = Workspace(settings)
        try:
            scratch.create(target.resolve(), body.model_dump(exclude={"path"}))
        finally:
            scratch.close()
            settings.write({"last_workspace": previous})
    return target.resolve()


def project_tools(
    settings: Settings, *, home: bool, read_only: bool = False, publish=None,
    project_workspace: Workspace | None = None,
) -> FunctionToolset:
    tools = FunctionToolset(max_retries=3)

    def request_open(ctx: RunContext, info: ProjectInfo) -> dict:
        """Ask the desktop to open `info` after this run; the Agent itself stays where it is."""
        if info.is_open:
            return {"requested": False, "already_open": True, "name": info.name, "path": info.path}
        # Use the registered spelling so the desktop can grant the same recent project.
        path = next((item for item in settings.read().get("recent", [])
                     if same_file(Path(item), Path(info.path))), None)
        if path is None:
            raise ModelRetry("该项目未登记在最近项目中，请引导用户通过文件对话框打开。")
        if publish is not None:
            publish(ctx.deps.run_id, {
                "type": "ACTIVITY_SNAPSHOT", "messageId": "project-open:" + ctx.deps.run_id,
                "activityType": "project_open", "replace": True,
                "content": {"path": path, "name": info.name},
            })
        return {
            "requested": True, "name": info.name, "path": path,
            "note": "The application opens this project automatically when your answer is "
                    "finished. Tell the user it will open; do not claim it is already open.",
        }

    def open_path(ctx: RunContext) -> Path | None:
        return None if home else ctx.deps.workspace.path

    def native_project_path(path: str) -> Path:
        try:
            target = Path(path).expanduser()
            if target.is_absolute():
                return target.resolve()
        except (OSError, RuntimeError, ValueError):
            pass
        raise ModelRetry("请使用 list_recent_projects 返回的本机项目绝对路径。")

    def resolve(ctx: RunContext, path: str | None) -> Path:
        if path:
            return native_project_path(path)
        current = open_path(ctx)
        if current is None:
            raise ModelRetry("No project is open; pass the project path (see list_recent_projects).")
        return current.resolve()

    @tools.tool(retries=1 if home else None)
    def list_recent_projects(
        ctx: RunContext, limit: Annotated[int, Field(ge=1)] = RECENT_PROJECT_LIMIT,
    ) -> list[dict]:
        """List recently opened projects, newest first, with names, paths and counts.

        Args:
            limit: Maximum number of projects to return. The recent history holds up to 10.
        """
        ctx.deps.check_binding()
        return recent_projects(settings, limit)

    @tools.tool
    def get_project(ctx: RunContext, path: str | None = None) -> ProjectInfo:
        """Read one project's metadata: name, code, region code, owner, description, counts.

        Omit path for the open project; otherwise pass a project folder path from
        list_recent_projects or create_project.
        """
        ctx.deps.check_binding()
        return read_project(resolve(ctx, path), open_path=open_path(ctx))

    @tools.tool
    def open_project(ctx: RunContext, path: str) -> dict:
        """Open a project in the application (switches the workspace after this answer ends).

        Pass a project folder path from list_recent_projects or create_project. Use it whenever
        the user asks to open, enter or switch to a project.
        """
        ctx.deps.check_binding()
        return request_open(ctx, read_project(native_project_path(path), open_path=open_path(ctx)))

    if read_only:
        return tools

    @tools.tool
    def create_project(
        ctx: RunContext,
        name: str = Field(min_length=1, max_length=120),
        region_code: str = Field(pattern=r"^\d{6}$"),
        code: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,40}$"),
        folder: str | None = None,
        open_after_create: bool = True,
    ) -> dict:
        """Create a new empty project folder; it does not become the open project.

        region_code is the 6-digit administrative division code and must come from the user; ask
        when it is missing. code is optional and generated when omitted. folder is the exact absolute
        path of the project folder when the user names one (it must be empty or not exist yet);
        omit it to use a new sub-folder of the projects folder in the user's home directory.
        With open_after_create (default) the application opens the new project when your answer is
        finished; set it false only if the user wants to stay where they are.
        """
        ctx.deps.check_binding()
        target = Path(folder).expanduser() if folder else projects_root(settings)
        if not target.is_absolute():
            raise ModelRetry("folder must be an absolute path.")
        (target.parent if folder else target).mkdir(parents=True, exist_ok=True)
        body = s.WorkspaceCreate(path=str(target), name=name, code=code, region_code=region_code)
        created = create_project_folder(settings, target, body, exact=bool(folder))
        info = read_project(created, open_path=open_path(ctx))
        if open_after_create:
            return request_open(ctx, info) | {"project": info.model_dump()}
        return {"requested": False, "project": info.model_dump()}

    if not home:
        @tools.tool
        def update_project(
            ctx: RunContext,
            name: str | None = Field(default=None, min_length=1, max_length=120),
            owner: str | None = None,
            description: str | None = None,
        ) -> ProjectInfo:
            """Edit the open project's name, owner or description; omitted fields stay unchanged."""
            ctx.deps.check_binding()
            workspace = ctx.deps.workspace
            changes = {"name": name, "owner": owner, "description": description}
            workspace.update("project", workspace.list("project")[0]["id"],
                             {key: value for key, value in changes.items() if value is not None})
            return read_project(workspace.require(), open_path=workspace.path)

    @tools.tool
    def delete_project(
        ctx: RunContext, path: str, confirm_name: str,
    ) -> dict:
        """Permanently delete a project folder with all its data. This cannot be undone.

        Only call this after the user explicitly asked to delete this project and confirmed its
        exact name in the conversation; confirm_name must equal the project name. The open project
        cannot be deleted.
        """
        ctx.deps.check_binding()
        target = native_project_path(path)
        active_workspace = project_workspace or ctx.deps.workspace
        with active_workspace.lock:
            current = active_workspace.path
            if current is not None and same_file(target, current):
                raise UserError("不能删除当前打开的项目", "project_open", 409)
            if same_file(target, ctx.deps.workspace.require()) or target.parent == target:
                raise UserError("不能删除该文件夹", "unsafe_path", 403)
            info = read_project(target)
            if confirm_name.strip() != info.name:
                raise ModelRetry("confirm_name does not match the project name; ask the user to confirm it.")
            with settings.lock:
                state = settings.read()
                update = {"recent": [item for item in state.get("recent", [])
                                     if not same_file(Path(item), target)]}
                if (last := state.get("last_workspace")) and same_file(Path(last), target):
                    update["last_workspace"] = None
                shutil.rmtree(target)
                settings.write(update)
        return {"deleted": True, "name": info.name, "path": str(target)}

    return tools
