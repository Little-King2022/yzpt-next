# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from alembic import command
from alembic.config import Config
from sqlalchemy import JSON, Integer, String, create_engine, delete, event, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import NullPool

from .core import Settings, UserError, inside, now, uid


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


class Workspace:
    def __init__(self, settings: Settings):
        self.path: Path | None = None
        self.engine: Any = None
        self.lock = threading.RLock()
        self.settings = settings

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
        self.engine = create_engine("sqlite:///" + str(path / "yzpt.db"), poolclass=NullPool)

        @event.listens_for(self.engine, "connect")
        def configure(connection, _record):
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA busy_timeout=10000")
            connection.execute("PRAGMA foreign_keys=ON")

    def migrate(self, existing: bool = False) -> None:
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
        with self.engine.begin() as connection:
            config.attributes["connection"] = connection
            if existing:
                from sqlalchemy import text

                version = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar()
                if version != "0001":
                    import sqlite3

                    backup = self.require() / ("yzpt.backup-" + uid() + ".db")
                    with sqlite3.connect(self.require() / "yzpt.db") as source:
                        with sqlite3.connect(backup) as target:
                            source.backup(target)
            command.upgrade(config, "head")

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
        import sqlite3

        if not (path / "yzpt.db").is_file():
            raise UserError("该文件夹不是育种表型项目", "not_workspace")
        try:
            with sqlite3.connect(
                f"file:{(path / 'yzpt.db').as_posix()}?mode=ro", uri=True
            ) as connection:
                connection.execute("SELECT version_num FROM alembic_version").fetchone()
                exists = connection.execute("SELECT id FROM entity WHERE kind='project'").fetchone()
                if exists is None:
                    raise ValueError("project missing")
        except (sqlite3.DatabaseError, ValueError) as error:
            raise UserError("项目数据库无效或版本不兼容", "invalid_workspace") from error
        with self.lock:
            self.connect(path)
            self.migrate(existing=True)
            with self.session() as session:
                for row in session.scalars(select(Entity).where(Entity.kind == "job")):
                    if row.data["state"] in ("queued", "running"):
                        import shutil

                        staging = inside(path, f"cache/{row.id}")
                        if staging.exists():
                            shutil.rmtree(staging)
                        row.data = row.data | {
                            "state": "failed",
                            "error_code": "interrupted",
                            "message": "任务因应用退出而中断",
                            "finished_at": now(),
                        }
            self.remember()
            return self.view()

    def close(self) -> None:
        with self.lock:
            if self.engine is not None:
                self.engine.dispose()
            self.path, self.engine = None, None

    def remember(self) -> None:
        recent = self.settings.read().get("recent", [])
        self.settings.write(
            {
                "last_workspace": str(self.path),
                "recent": [str(self.path)] + [p for p in recent if p != str(self.path)][:9],
            }
        )

    def view(self) -> dict:
        return {
            "path": str(self.path) if self.path else None,
            "project": self.list("project")[0] if self.path else None,
        }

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
                self.serialize(row) for row in session.scalars(query.order_by(Entity.created_at))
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
            session.flush()
            return self.serialize(row)

    def update(self, kind: str, identifier: str, data: dict) -> dict:
        with self.session() as session:
            data = {key: value for key, value in data.items() if key != "code" or value is not None}
            self.get(kind, identifier)
            row = session.get(Entity, identifier)
            assert row is not None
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
            return summary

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
