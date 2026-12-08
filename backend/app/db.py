from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterator

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from loguru import logger
from sqlalchemy import (
    JSON,
    URL,
    Integer,
    String,
    create_engine,
    delete,
    event,
    func,
    literal_column,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import QueuePool
from sqlalchemy.sql.elements import ColumnElement

from .core import Settings, UserError, inside, now, sqlite_file_uri, sqlite_readonly_uri, uid

MODEL_FRAME_PENDING = "model.frame_pending"


def json_text(column: Any, key: str) -> ColumnElement[Any]:
    """Use a literal JSON path so SQLite can match expression indexes."""
    if not key.isidentifier():
        raise ValueError("JSON index keys must be identifiers")
    return func.json_extract(column, literal_column(f"'$.\"{key}\"'"))


# Keep this predicate identical to the partial index in migration 0003.
APPLICATION_EVENT_FILTER = literal_column(
    "json_extract(data, '$.\"type\"') NOT IN "
    "('agui', 'ui.chunk', 'text.delta', 'model.frame_pending')"
)

# Alembic's `op` and `context` are process-wide proxies, so two databases cannot migrate at once.
_MIGRATION_LOCK = threading.Lock()


class Base(DeclarativeBase):
    pass


class Entity(Base):
    __tablename__ = "entity"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, index=True)
    parent_id: Mapped[str | None] = mapped_column(String, index=True)
    code: Mapped[str] = mapped_column(String, default="")
    name: Mapped[str] = mapped_column(String, default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)
    deleted_at: Mapped[str | None] = mapped_column(String, nullable=True)


class Plot(Base):
    __tablename__ = "plot"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    observation_id: Mapped[str] = mapped_column(String, index=True)
    field_id: Mapped[str] = mapped_column(String, index=True)
    plot_code: Mapped[str] = mapped_column(String)
    plot_seq: Mapped[int] = mapped_column(Integer)
    geom: Mapped[dict] = mapped_column(JSON)
    crs: Mapped[str] = mapped_column(String)
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class AgentRun(Base):
    __tablename__ = "agent_run"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    request_id: Mapped[str] = mapped_column(String, unique=True)
    payload_hash: Mapped[str] = mapped_column(String)
    predecessor_run_id: Mapped[str | None] = mapped_column(String, unique=True)
    data: Mapped[dict] = mapped_column(JSON)


class RunEvent(Base):
    __tablename__ = "run_event"
    __table_args__ = {"sqlite_autoincrement": True}
    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str | None] = mapped_column(String, index=True)
    data: Mapped[dict] = mapped_column(JSON)


class AgentCheckpoint(Base):
    __tablename__ = "agent_checkpoint"
    run_id: Mapped[str] = mapped_column(String, primary_key=True)
    sdk_version: Mapped[str] = mapped_column(String)
    data: Mapped[list] = mapped_column(JSON)


class ControlRequest(Base):
    __tablename__ = "control_request"
    request_id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, index=True)
    payload_hash: Mapped[str] = mapped_column(String)
    data: Mapped[dict] = mapped_column(JSON)


class ToolEffect(Base):
    __tablename__ = "tool_effect"
    operation_key: Mapped[str] = mapped_column(String, primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String)
    job_id: Mapped[str | None] = mapped_column(String, index=True)
    data: Mapped[dict] = mapped_column(JSON)


class Workspace:
    def __init__(self, settings: Settings):
        self.path: Path | None = None
        self.engine: Any = None
        self.lock = threading.RLock()
        self.settings = settings
        self.epoch = uid()

    def require(self) -> Path:
        if self.path is None:
            raise UserError("尚未打开项目", "workspace_closed", 409)
        return self.path

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self.lock:
            self.require()
            with Session(self.engine, expire_on_commit=False) as session:
                with session.begin():
                    yield session

    def connect(self, path: Path) -> None:
        if self.engine is not None:
            self.engine.dispose()
        self.path = path
        self.epoch = uid()
        self.engine = create_engine(
            URL.create("sqlite", database=str(path / "yzpt.db")),
            poolclass=QueuePool,
            connect_args={"check_same_thread": False},
            pool_size=5,
            # Nested workspace sessions already serialize under the reentrant lock.
            # Overflow connections close on return instead of limiting nesting depth.
            max_overflow=-1,
        )

        @event.listens_for(self.engine, "connect")
        def configure(connection, _record):
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA busy_timeout=10000")
            connection.execute("PRAGMA foreign_keys=ON")

    def migrate(self, existing: bool = False) -> None:
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
        head = ScriptDirectory.from_config(config).get_current_head()
        with self.engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
        if current == head:
            return
        backup = None
        if existing:
            backup = self.require() / ("yzpt.backup-" + uid() + ".db")
            with sqlite3.connect(self.require() / "yzpt.db") as source:
                with sqlite3.connect(backup) as target:
                    source.backup(target)
        try:
            with _MIGRATION_LOCK, self.engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        except Exception:
            if backup:
                self.engine.dispose()
                with sqlite3.connect(backup) as source:
                    with sqlite3.connect(self.require() / "yzpt.db") as target:
                        source.backup(target)
            raise

    def binding(self) -> dict:
        with self.lock:
            return {
                "workspace_id": self.list("project")[0]["id"],
                "workspace_epoch": self.epoch,
                "path": str(self.require()),
            }

    def assert_binding(self, binding: dict) -> None:
        if self.binding() != binding:
            raise UserError("项目已切换，运行上下文已失效", "workspace_changed", 409)

    def create(self, path: Path, data: dict) -> dict:
        with self.lock:
            if (path / "yzpt.db").exists() or (path.exists() and any(path.iterdir())):
                raise UserError("项目文件夹必须为空", "workspace_not_empty", 409)
            path.mkdir(parents=True, exist_ok=True)
            self.connect(path)
            self.migrate()
            for name in [
                "rasters",
                "vectors",
                "plots",
                "pointclouds",
                "tables",
                "results",
                "reports",
                "thumbnails",
                "cache",
            ]:
                (path / name).mkdir(exist_ok=True)
            self.add("project", data)
            presets = json.loads(
                (Path(__file__).parents[2] / "resources/seed/sensors.json").read_text("utf-8")
            )
            for sensor in presets:
                self.add("sensor", sensor)
            self.remember()
            return self.view()

    def open(self, path: Path) -> dict:
        database = path / "yzpt.db"
        if not database.is_file():
            raise UserError("该文件夹不是表型解析项目", "not_workspace")

        def validate(connection: sqlite3.Connection) -> None:
            connection.execute("SELECT version_num FROM alembic_version").fetchone()
            exists = connection.execute(
                "SELECT id FROM entity WHERE kind='project' AND deleted_at IS NULL LIMIT 1"
            ).fetchone()
            if exists is None:
                raise ValueError("project missing")

        try:
            try:
                with closing(sqlite3.connect(sqlite_readonly_uri(database), uri=True)) as connection:
                    validate(connection)
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode not in {sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY_RECOVERY}:
                    raise
                # A writable handle can initialize or recover WAL before checking the schema.
                logger.debug("Retrying workspace validation with WAL recovery: {}", error.sqlite_errorname)
                with closing(sqlite3.connect(sqlite_file_uri(database) + "?mode=rw", uri=True)) as connection:
                    connection.execute("PRAGMA query_only=ON")
                    validate(connection)
        except (sqlite3.DatabaseError, ValueError) as error:
            logger.warning("Workspace database validation failed: {}", error)
            raise UserError("项目数据库无效或版本不兼容", "invalid_workspace") from error
        with self.lock:
            from .agent.script_tools import ScriptToolRegistry

            # Keep the current binding valid until the new database has passed recovery.
            candidate = Workspace(self.settings)
            try:
                candidate.connect(path)
                candidate.migrate(existing=True)
                candidate.reconcile_interrupted()
                ScriptToolRegistry(candidate).migrate_filenames()
                result = candidate.view()
                candidate.remember()
            except Exception:
                candidate.close()
                raise
            if self.engine is not None:
                self.engine.dispose()
            self.path, self.engine, self.epoch = candidate.path, candidate.engine, candidate.epoch
            return result

    def close(self) -> None:
        with self.lock:
            if self.engine is not None:
                self.engine.dispose()
            self.path, self.engine = None, None
            self.epoch = uid()

    def reconcile_interrupted(self) -> None:
        """Settle durable work left by a previous application process."""
        path = self.require()
        from .agent.publication import recover_publications

        recover_publications(self)
        with self.session() as session:
            session.execute(delete(RunEvent).where(json_text(RunEvent.data, "type") == MODEL_FRAME_PENDING))
            workspace_id = self.list("project")[0]["id"]

            def recovery_event(event_type: str, payload: dict, run_id: str | None = None):
                session.add(
                    RunEvent(
                        run_id=run_id,
                        data={
                            "schema_version": 1,
                            "at": now(),
                            "workspace_id": workspace_id,
                            "run_id": run_id,
                            "type": event_type,
                            "payload": payload,
                        },
                    )
                )

            interrupted = ("queued", "running")
            for row in session.scalars(select(Entity).where(
                Entity.kind == "job", Entity.data["state"].as_string().in_(interrupted),
            )):
                row.data = row.data | {
                    "state": "failed",
                    "error_code": "interrupted",
                    "message": "任务因应用退出而中断",
                    "finished_at": now(),
                }
                if row.data.get("operation_key"):
                    effect = session.get(ToolEffect, row.data["operation_key"])
                    if effect:
                        effect.data = effect.data | {
                            "state": "failed",
                            "error_code": "interrupted",
                        }
                if row.data.get("type") == "native_exec":
                    from .agent.publication import write_journal

                    run_directory = inside(
                        path, "results/agent/" + row.data["params"]["run_id"]
                    )
                    for execution_path in run_directory.glob("*/execution.json"):
                        execution = json.loads(execution_path.read_text("utf-8"))
                        if (
                            execution.get("job_id") == row.id
                            and execution.get("state") == "running"
                        ):
                            execution.update(
                                state="interrupted",
                                finished_at=now(),
                                error="应用退出导致执行中断",
                            )
                            write_journal(execution_path, execution)
                recovery_event("job.finished", row.data, row.data.get("owner_run_id"))
            for run in session.scalars(select(AgentRun).where(
                json_text(AgentRun.data, "status").in_(interrupted),
            )):
                if run.data["status"] == "queued" and run.data.get("job_completion"):
                    run.data = run.data | {"workspace_epoch": self.epoch}
                else:
                    run.data = run.data | {
                        "status": "interrupted",
                        "error_code": "interrupted",
                        "message": "运行因应用退出而中断",
                        "finished_at": now(),
                    }
                    recovery_event("agent.state_changed", {"status": "interrupted"}, run.id)
            for control in session.scalars(select(ControlRequest).where(
                ControlRequest.data["status"].as_string() == "pending",
            )):
                run = session.get(AgentRun, control.run_id)
                if (run and run.data["status"] == "waiting_job" and control.data["action"] == "continue"
                        and control.data.get("payload", {}).get("job_ids")):
                    continue  # The completion callback will retry this durable request.
                outcome = "rejected"
                successor = run.data.get("continuation_run_id") if run else None
                if run and control.data["action"] == "cancel":
                    if run.data["status"] not in {"completed", "cancelled", "failed"}:
                        run.data = run.data | {"status": "cancelled", "watched_jobs": [], "finished_at": now()}
                        outcome = "applied"
                        recovery_event("agent.state_changed", {"status": "cancelled"}, run.id)
                    else:
                        outcome = "noop"
                elif run and run.data["status"] == "waiting_job" and control.data["action"] == "pause":
                    run.data = run.data | {"status": "paused", "watched_jobs": [], "finished_at": now()}
                    outcome = "applied"
                    recovery_event("agent.state_changed", {"status": "paused"}, run.id)
                elif successor and control.data["action"] == "continue":
                    outcome = "applied"
                control.data = control.data | {
                    "status": "acknowledged",
                    "outcome": outcome,
                    "acknowledged_at": now(),
                    "successor_run_id": successor,
                }
                recovery_event("control.acknowledged", control.data, control.run_id)

    def remember(self) -> None:
        from .demo import is_demo_session_path

        if self.path and is_demo_session_path(self.settings, self.path):
            self.settings.write({"last_workspace": str(self.path)})
            return
        recent = self.settings.read().get("recent", [])
        self.settings.write(
            {
                "last_workspace": str(self.path),
                "recent": [str(self.path)] + [p for p in recent if p != str(self.path)][:9],
            }
        )

    def view(self) -> dict:
        with self.lock:
            return {
                "path": str(self.path) if self.path else None,
                "project": self.list("project")[0] if self.path else None,
            }

    def event_cursor(self) -> int:
        with self.session() as session:
            return session.scalar(select(func.max(RunEvent.event_id))) or 0

    @staticmethod
    def serialize(row: Entity) -> dict:
        return {
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "parent_id": row.parent_id,
            "data": row.data,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    def get(self, kind: str, identifier: str) -> dict:
        with self.session() as session:
            row = session.get(Entity, identifier)
            if row is None or row.kind != kind or row.deleted_at:
                raise UserError("记录不存在或已删除", "not_found", 404)
            return self.serialize(row)

    def list(self, kind: str, parent_id: str | None = None) -> list[dict]:
        with self.session() as session:
            query = select(Entity).where(Entity.kind == kind, Entity.deleted_at.is_(None))
            if parent_id:
                query = query.where(Entity.parent_id == parent_id)
            return [
                self.serialize(row)
                for row in session.scalars(query.order_by(Entity.created_at, literal_column("entity.rowid")))
            ]

    def add(
        self, kind: str, data: dict, parent_id: str | None = None, identifier: str | None = None
    ) -> dict:
        with self.session() as session:
            data = dict(data)
            if kind in {"project", "experiment", "observation", "field"} and not data.get("code"):
                prefix = {"project": "PRJ", "experiment": "T", "observation": "R", "field": "F"}[
                    kind
                ]
                # Deleted codes remain reserved. Allocation and insertion share the workspace lock.
                used = set(
                    session.scalars(
                        select(Entity.code).where(
                            Entity.kind == kind, Entity.parent_id == parent_id
                        )
                    )
                )
                number = 1
                while f"{prefix}{number:02d}" in used:
                    number += 1
                if kind == "field" and number > 99:
                    raise UserError("田块数量已达上限", "field_limit")
                data["code"] = f"{prefix}{number:02d}"
            if data.get("code") and session.scalar(
                select(Entity).where(
                    Entity.kind == kind,
                    Entity.parent_id == parent_id,
                    Entity.code == data["code"],
                    Entity.deleted_at.is_(None),
                )
            ):
                raise UserError("编码已存在", "duplicate_code", 409)
            row = Entity(
                id=identifier or uid(),
                kind=kind,
                parent_id=parent_id,
                code=data.get("code", ""),
                name=data.get("name", ""),
                data=data,
                created_at=now(),
                updated_at=now(),
            )
            session.add(row)
            self.audit(session, "create", row.id, {"kind": kind})
            self.hierarchy_changed(session, kind, row.id)
            session.flush()
            return self.serialize(row)

    def update(self, kind: str, identifier: str, data: dict, *, revision: str | None = None) -> dict:
        with self.session() as session:
            data = {key: value for key, value in data.items() if key != "code" or value is not None}
            self.get(kind, identifier)
            row = session.get(Entity, identifier)
            assert row is not None
            if revision is not None and row.updated_at != revision:
                raise UserError("记录已更新，草稿尚未保存", "revision_conflict", 409)
            code = data.get("code", row.code)
            if code and session.scalar(
                select(Entity).where(
                    Entity.id != identifier,
                    Entity.kind == kind,
                    Entity.parent_id == row.parent_id,
                    Entity.code == code,
                    Entity.deleted_at.is_(None),
                )
            ):
                raise UserError("编码已存在", "duplicate_code", 409)
            row.data = row.data | data
            row.code, row.name, row.updated_at = code, data.get("name", row.name), now()
            self.audit(session, "update", identifier, {"kind": kind})
            self.hierarchy_changed(session, kind, identifier)
            return self.serialize(row)

    def _cascade(self, session: Session, identifier: str, stamp: str | None) -> dict:
        from sqlalchemy import func

        summary = {"deleted": stamp is not None, "observations": 0, "datasets": 0, "plots": 0}
        stack = [identifier]
        while stack:
            current = stack.pop()
            summary["plots"] += (
                session.scalar(
                    select(func.count()).select_from(Plot).where(Plot.observation_id == current)
                )
                or 0
            )
            if stamp:
                session.execute(delete(Plot).where(Plot.observation_id == current))
            for child in session.scalars(
                select(Entity).where(
                    Entity.parent_id == current,
                    Entity.kind != "audit",
                    Entity.deleted_at.is_(None),
                )
            ):
                if stamp:
                    child.deleted_at = stamp
                if child.kind == "observation":
                    summary["observations"] += 1
                if child.kind == "dataset":
                    summary["datasets"] += 1
                stack.append(child.id)
        return summary

    def preview_delete(self, kind: str, identifier: str) -> dict:
        with self.session() as session:
            self.get(kind, identifier)
            return self._cascade(session, identifier, None)

    def delete(self, kind: str, identifier: str, cascade: bool = False) -> dict:
        with self.session() as session:
            self.get(kind, identifier)
            if not cascade:
                if session.scalar(
                    select(Entity).where(
                        Entity.parent_id == identifier,
                        Entity.kind.not_in(["audit", "draft"]),
                        Entity.deleted_at.is_(None),
                    )
                ):
                    raise UserError("该记录仍包含子项，无法删除", "has_children", 409)
                if kind == "observation" and session.scalar(
                    select(Plot).where(Plot.observation_id == identifier)
                ):
                    raise UserError("观测仍包含数字小区，无法删除", "has_plots", 409)
            stamp = now()
            summary = self._cascade(session, identifier, stamp)
            row = session.get(Entity, identifier)
            assert row is not None
            row.deleted_at = stamp
            self.audit(session, "delete", identifier, {"kind": kind, "cascade": cascade} | summary)
            self.hierarchy_changed(session, kind, identifier)
            return summary

    def hierarchy_changed(self, session: Session, kind: str, identifier: str) -> None:
        """Persist list invalidation with the write, shared by Classic and Agent adapters."""
        hierarchy = kind in {"experiment", "observation", "sensor"}
        if not hierarchy and not kind.startswith("cv_") and kind not in {
            "project", "field", "dataset", "trial_layout", "trial_assignment", "measurement_batch",
            "phenotype_result_set", "field_book", "field_pairing", "selection_set", "selection_decision",
            "plot_comparison", "boundary_review", "quality_review", "agent_library",
            "model_release", "annotation_set",
        }:
            return
        session.add(RunEvent(data={
            "schema_version": 1, "at": now(), "type": "domain.changed",
            "workspace_id": identifier if kind == "project" else self.binding()["workspace_id"],
            "payload": {"operation": "hierarchy.changed" if hierarchy else "record.changed", "kind": kind, "id": identifier},
        }))

    @staticmethod
    def audit(session: Session, action: str, target: str, detail: dict) -> None:
        session.add(
            Entity(
                id=uid(),
                kind="audit",
                name=action,
                parent_id=target,
                data=detail,
                created_at=now(),
                updated_at=now(),
            )
        )
