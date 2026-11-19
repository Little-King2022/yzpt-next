"""Copy real, precomputed demo evidence into disposable sessions; source data stays read-only.

Session directories are application workspaces, not native-execution sandboxes. Historical
source_path provenance is retained and does not restrict what user-authorized native code can do.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .core import Settings, UserError, now, sqlite_readonly_uri, uid
from .schemas import WorkspaceView

MARKER = "demo-session.json"
MANIFEST = "demo-manifest.json"
SESSION_ID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
PATH_KINDS = {"dataset", "artifact", "algorithm_run", "trait_measurement", "phenotype_recipe",
              "analysis", "report", "raster_regression", "pointcloud_result", "job"}


class DemoScene(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: Literal["map", "plots", "measurements", "models", "pointcloud", "regression", "agentic"]
    observation_id: str | None = None
    dataset_id: str | None = None
    entity_id: str | None = None
    conversation_id: str | None = None
    run_id: str | None = None
    available: bool = True


class DemoManifest(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: Literal[1]
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=40)
    scenes: list[DemoScene] = Field(max_length=7)

    @field_validator("scenes")
    @classmethod
    def unique_scenes(cls, value):
        if len({item.id for item in value}) != len(value):
            raise ValueError("演示场景重复")
        return value


class DemoState(BaseModel):
    available: bool
    active: bool
    name: str = ""
    version: str = ""
    workspace: WorkspaceView
    scenes: list[DemoScene] = Field(default_factory=list)


def _link(path: Path) -> bool:
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return path.is_symlink() or bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _sessions(settings: Settings) -> Path:
    return settings.directory.resolve() / "demo" / "sessions"


def _controlled(settings: Settings, path: Path) -> bool:
    try:
        expected = _sessions(settings)
        candidate = path.absolute()
        if not SESSION_ID.fullmatch(candidate.name) or candidate.parent != expected:
            return False
        for part in [settings.directory, expected.parent, expected, candidate, candidate / MARKER]:
            if _link(part):
                return False
        marker = json.loads((candidate / MARKER).read_text("utf-8"))
        return marker.get("schema_version") == 1 and marker.get("session_id") == candidate.name
    except (OSError, ValueError, TypeError):
        return False


def is_demo_session_path(settings: Settings, path: Path | str | None) -> bool:
    """Recognize controlled sessions for recent-project filtering, including their first open."""
    return bool(path and _controlled(settings, Path(path)))


def _excluded(relative: Path) -> bool:
    parts = [part.casefold() for part in relative.parts]
    return bool(parts and parts[0] in {"cache", "plots"}) or parts[:2] == ["results", "job-publication"] or any(
        part == "provider-context" or part.startswith("provider-context.") for part in parts)


def _relative(root: Path, value: str) -> Path:
    normalized = value.replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    if (not normalized or not parts or "\x00" in normalized or PureWindowsPath(value).drive
            or normalized.startswith("/") or ".." in parts or any(":" in part for part in parts)):
        raise UserError("演示成果包含无效的相对路径", "demo_unsafe_path")
    relative = Path(*parts)
    if _excluded(relative):
        raise UserError("演示成果不能引用缓存或草稿", "demo_unsafe_path")
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise UserError("演示成果路径超出种子目录", "demo_unsafe_path")
    current = root
    for part in relative.parts:
        current /= part
        if current.exists() and _link(current):
            raise UserError("演示成果不能引用符号链接", "demo_unsafe_path")
    if not path.exists():
        raise UserError("演示成果文件缺失", "demo_file_missing")
    return path


def _paths(root: Path, value, *, files: bool = True) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"path_rel", "thumbnail_rel", "preview_rel"} and item:
                if not isinstance(item, str):
                    raise UserError("演示成果路径格式无效", "demo_unsafe_path")
                _relative(root, item)
            elif files and key == "files" and item:
                if not isinstance(item, list) or any(not isinstance(path, str) for path in item):
                    raise UserError("演示成果文件清单无效", "demo_unsafe_path")
                for path in item:
                    _relative(root, path)
            else:
                _paths(root, item, files=files)
    elif isinstance(value, list):
        for item in value:
            _paths(root, item, files=files)


def _read_manifest(root: Path) -> DemoManifest:
    if _link(root) or _link(root / MANIFEST) or _link(root / "yzpt.db"):
        raise UserError("演示种子不能使用符号链接", "demo_unsafe_path")
    try:
        return DemoManifest.model_validate(json.loads((root / MANIFEST).read_text("utf-8")))
    except (OSError, ValueError, ValidationError) as error:
        raise UserError("演示种子清单无效或缺失", "demo_unavailable", 404) from error


def _database(root: Path) -> sqlite3.Connection:
    # Immutable, read-only access neither creates WAL/SHM files nor changes the seed database.
    return sqlite3.connect(sqlite_readonly_uri(root / "yzpt.db", immutable=True), uri=True)


def _validate_seed(root: Path, manifest: DemoManifest) -> None:
    wal = root / "yzpt.db-wal"
    if wal.exists() and wal.stat().st_size:
        raise UserError("演示种子数据库尚未完成检查点", "demo_seed_not_finalized")
    try:
        with closing(_database(root)) as connection:
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise UserError("演示数据库无效", "demo_invalid_database")
            records = connection.execute("SELECT id,kind,parent_id,data FROM entity WHERE deleted_at IS NULL").fetchall()
            entities = {row[0]: row for row in records}
            if not any(row[1] == "project" for row in records):
                raise UserError("演示种子没有项目", "demo_invalid_database")
            for _, kind, _, raw in records:
                if kind == "draft":
                    continue
                data = json.loads(raw)
                if kind == "job" and data.get("state") in {"queued", "running"}:
                    raise UserError("演示种子仍有计算任务运行", "demo_seed_busy", 409)
                _paths(root, data, files=kind in PATH_KINDS)
            for (raw,) in connection.execute("SELECT data FROM agent_run"):
                if json.loads(raw).get("status") in {"queued", "running", "waiting_job", "cancelling"}:
                    raise UserError("演示种子仍有 Agent 运行", "demo_seed_busy", 409)
            for scene in manifest.scenes:
                if not scene.available:
                    continue
                for key, kind in (("observation_id", "observation"), ("dataset_id", "dataset"),
                                  ("conversation_id", "agent_session")):
                    reference = getattr(scene, key)
                    if reference and (reference not in entities or entities[reference][1] != kind):
                        raise UserError("演示场景引用不存在", "demo_scene_missing")
                if scene.entity_id and scene.entity_id not in entities:
                    raise UserError("演示场景成果不存在", "demo_scene_missing")
                if scene.dataset_id and scene.observation_id and entities[scene.dataset_id][2] != scene.observation_id:
                    raise UserError("演示影像不属于场景观测", "demo_scene_missing")
                if scene.run_id and not connection.execute("SELECT 1 FROM agent_run WHERE id=?", (scene.run_id,)).fetchone():
                    raise UserError("演示场景会话记录不存在", "demo_scene_missing")
    except (sqlite3.DatabaseError, ValueError, TypeError) as error:
        raise UserError("演示数据库无效", "demo_invalid_database") from error


class DemoService:
    def __init__(self, workspace, settings, jobs, agent_runtime, home_runtime):
        self.ws, self.settings, self.jobs = workspace, settings, jobs
        self.agent, self.home = agent_runtime, home_runtime

    def seed_path(self) -> Path:
        configured = self.settings.read().get("demo_seed_path")
        if configured:
            return Path(configured)
        package = Path(__file__).resolve().parents[2]
        development = package / "resources/demo/yancheng-v1"
        packaged = package / "demo/yancheng-v1"
        return development if development.is_dir() or not packaged.is_dir() else packaged

    def _active(self) -> dict | None:
        value = self.settings.read().get("demo_session")
        if not isinstance(value, dict) or not self.ws.path or not value.get("path"):
            return None
        path = Path(value["path"])
        if self.ws.path.resolve() != path.resolve() or not _controlled(self.settings, path):
            return None
        return value

    def state(self) -> DemoState:
        with self.ws.lock:
            manifest = None
            available = False
            try:
                seed = self.seed_path()
                manifest = _read_manifest(seed)
                available = (seed / "yzpt.db").is_file()
            except (UserError, OSError):
                pass
            active = self._active()
            if active:
                try:
                    manifest = _read_manifest(Path(active["path"]))
                except (UserError, OSError):
                    pass
            return DemoState(available=available, active=active is not None,
                name=manifest.name if manifest else "", version=manifest.version if manifest else "",
                workspace=self.ws.view(), scenes=manifest.scenes if manifest else [])

    def _idle(self) -> None:
        for runtime in (self.agent, self.home):
            if runtime is not None:
                runtime.require_idle()
        self.jobs.require_idle()

    def _clone(self, previous: dict) -> Path:
        seed = self.seed_path().absolute()
        if not seed.is_dir() or not (seed / "yzpt.db").is_file():
            raise UserError("演示数据尚未安装", "demo_unavailable", 404)
        manifest = _read_manifest(seed)
        _validate_seed(seed, manifest)
        if self.ws.path and self.ws.path.resolve() == seed.resolve():
            raise UserError("请先关闭只读演示种子项目", "demo_seed_is_current", 409)
        base = _sessions(self.settings)
        if base.resolve().is_relative_to(seed.resolve()):
            raise UserError("演示会话目录不能位于种子目录内", "demo_unsafe_path")
        for directory in (self.settings.directory, base.parent, base):
            if directory.exists() and _link(directory):
                raise UserError("演示会话目录不能使用符号链接", "demo_unsafe_path")
        base.mkdir(parents=True, exist_ok=True)
        session_id = uid()
        target = base / session_id
        target.mkdir()
        for directory, child_dirs, filenames in os.walk(seed, followlinks=False):
            relative = Path(directory).relative_to(seed)
            child_dirs[:] = [name for name in child_dirs if not _excluded(relative / name)
                              and not _link(Path(directory) / name)]
            for filename in filenames:
                item = relative / filename
                source = seed / item
                if (filename == "yzpt.db" or filename.startswith("yzpt.db-")
                        or item.name == MARKER or _excluded(item) or _link(source)):
                    continue
                destination = target / item
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
        with closing(_database(seed)) as original, closing(sqlite3.connect(target / "yzpt.db")) as destination:
            original.backup(destination)
            destination.execute("DELETE FROM entity WHERE kind='draft'")
            destination.commit()
            destination.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        marker = previous | {"schema_version": 1, "session_id": session_id,
            "created_at": now(), "seed_path": str(seed), "name": manifest.name, "version": manifest.version}
        (target / MARKER).write_text(json.dumps(marker, ensure_ascii=False), encoding="utf-8")
        _validate_seed(target, manifest)
        return target

    def _switch(self, target: Path | None, update: dict) -> None:
        before = self.settings.read()
        previous = self.ws.path
        try:
            if target is None:
                self.ws.close()
            else:
                self.ws.open(target)
            self.settings.write(update)
        except Exception:
            if previous is not None:
                self.ws.connect(previous)
            else:
                self.ws.close()
            self.settings.write({key: before.get(key) for key in ("recent", "last_workspace", "demo_session")})
            raise

    def enter(self) -> DemoState:
        with self.ws.lock:
            if self._active():
                return self.state()
            self._idle()
            settings = self.settings.read()
            previous = {"previous_workspace": str(self.ws.path) if self.ws.path else None,
                "previous_last_workspace": settings.get("last_workspace"),
                "previous_recent": settings.get("recent", [])}
            target = self._clone(previous)
            self._switch(target, {"demo_session": previous | {"path": str(target)},
                "last_workspace": str(target), "recent": previous["previous_recent"]})
            return self.state()

    def reset(self) -> DemoState:
        with self.ws.lock:
            active = self._active()
            if active is None:
                raise UserError("当前未进入演示模式", "demo_not_active", 409)
            self._idle()
            previous = {key: active.get(key) for key in (
                "previous_workspace", "previous_last_workspace", "previous_recent")}
            target = self._clone(previous)
            self._switch(target, {"demo_session": previous | {"path": str(target)},
                "last_workspace": str(target), "recent": previous["previous_recent"] or []})
            return self.state()

    def exit(self) -> DemoState:
        with self.ws.lock:
            active = self._active()
            if active is None:
                return self.state()
            self._idle()
            previous = Path(active["previous_workspace"]) if active.get("previous_workspace") else None
            if previous and (previous.resolve() == self.seed_path().resolve() or not (previous / "yzpt.db").is_file()):
                previous = None
            self._switch(previous, {"demo_session": None, "last_workspace": str(previous) if previous else None,
                "recent": active.get("previous_recent") or []})
            return self.state()


def demo_router(ws, settings, jobs, agent_runtime, home_runtime) -> APIRouter:
    service = DemoService(ws, settings, jobs, agent_runtime, home_runtime)
    router = APIRouter(prefix="/api/v1/demo")

    @router.get("", response_model=DemoState)
    def state():
        return service.state()

    @router.post("/enter", response_model=DemoState)
    def enter():
        return service.enter()

    @router.post("/reset", response_model=DemoState)
    def reset():
        return service.reset()

    @router.post("/exit", response_model=DemoState)
    def leave():
        return service.exit()

    return router
