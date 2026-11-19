"""Conversation and folder organisation for the Agentic workspace.

Sessions are the existing ``agent_session`` entities; folders are ``agent_folder`` entities in the
same workspace database, so organisation travels with the project and needs no migration.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..core import UserError, now, uid
from ..db import Entity, RunEvent, Workspace
from .models import AgentModelSelection

ACTIVE = {"queued", "running", "waiting_job"}


class FolderView(BaseModel):
    id: str
    name: str
    created_at: str
    updated_at: str
    order: int = 0


class FolderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)


class SessionPatch(BaseModel):
    """Partial session update; omitted fields are left unchanged."""

    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=120)
    folder_id: str | None = Field(default=None, max_length=128)
    move: bool = False
    pinned: bool | None = None
    model_selection: AgentModelSelection | None = None


class TitleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=128)


def _clean(name: str, limit: int) -> str:
    value = " ".join(name.split())
    if not value or len(value) > limit:
        raise UserError("名称无效", "invalid_name")
    return value


class Conversations:
    def __init__(self, workspace: Workspace):
        self.ws = workspace

    def folders(self) -> list[dict]:
        rows = self.ws.list("agent_folder")
        return sorted(
            (row["data"] for row in rows), key=lambda item: (item.get("order", 0), item["name"]),
        )

    def create_folder(self, body: FolderCreate) -> dict:
        name = _clean(body.name, 80)
        stamp = now()
        identifier = uid()
        data = {"id": identifier, "name": name, "created_at": stamp, "updated_at": stamp,
                "order": len(self.folders())}
        self.ws.add("agent_folder", data | {"name": name}, identifier=identifier)
        return data

    def rename_folder(self, folder_id: str, body: FolderCreate) -> dict:
        name = _clean(body.name, 80)
        with self.ws.session() as session:
            row = self._folder(session, folder_id)
            row.data = row.data | {"name": name, "updated_at": now()}
            row.name, row.updated_at = name, now()
            return row.data

    def delete_folder(self, folder_id: str) -> dict:
        """Delete a folder; its conversations move to the root and are never deleted with it."""
        with self.ws.session() as session:
            row = self._folder(session, folder_id)
            stamp = now()
            moved = 0
            for session_row in session.scalars(select(Entity).where(
                Entity.kind == "agent_session", Entity.deleted_at.is_(None),
            )):
                if session_row.data.get("folder_id") == folder_id:
                    session_row.data = session_row.data | {"folder_id": None, "updated_at": stamp}
                    moved += 1
            row.deleted_at = stamp
            return {"id": folder_id, "moved_sessions": moved}

    @staticmethod
    def _folder(session, folder_id: str) -> Entity:
        row = session.get(Entity, folder_id)
        if row is None or row.kind != "agent_folder" or row.deleted_at:
            raise UserError("文件夹不存在", "folder_not_found", 404)
        return row

    @staticmethod
    def _session(session, session_id: str) -> Entity:
        row = session.get(Entity, session_id)
        if row is None or row.kind != "agent_session" or row.deleted_at:
            raise UserError("会话不存在", "conversation_not_found", 404)
        return row

    def update_session(self, session_id: str, body: SessionPatch) -> dict:
        with self.ws.session() as session:
            row = self._session(session, session_id)
            changes: dict = {"updated_at": now()}
            if body.title is not None:
                title = _clean(body.title, 120)
                changes |= {"title": title, "title_source": "manual"}
                row.name = title
            if body.move:
                if body.folder_id:
                    self._folder(session, body.folder_id)
                changes["folder_id"] = body.folder_id or None
            if body.pinned is not None:
                changes["pinned"] = body.pinned
            if body.model_selection is not None:
                changes["model_selection"] = body.model_selection.model_dump()
            row.data = row.data | changes
            row.updated_at = changes["updated_at"]
            if body.model_selection is not None:
                session.add(RunEvent(data={
                    "schema_version": 1, "at": row.updated_at,
                    "workspace_id": self.ws.binding()["workspace_id"],
                    "conversation_id": session_id, "type": "session.updated", "payload": row.data,
                }))
            return row.data

    def delete_session(self, session_id: str, runs: list[dict]) -> dict:
        """Soft-delete a conversation. Runs, events and artifacts stay as audit evidence."""
        if any(run["conversation_id"] == session_id and run["status"] in ACTIVE for run in runs):
            raise UserError("会话仍在运行，请先取消", "conversation_running", 409)
        with self.ws.session() as session:
            row = self._session(session, session_id)
            row.deleted_at = now()
            return {"id": session_id, "deleted": True}

    def get(self, session_id: str) -> dict:
        with self.ws.session() as session:
            return self._session(session, session_id).data

    def set_generated_title(
        self, session_id: str, title: str, *, workspace_epoch: str,
        manual_revision: str | None = None,
    ) -> dict | None:
        """Save a generated title and publish its update in the current workspace."""
        title = " ".join(title.split()).strip(" \"'“”‘’。.")[:60]
        if not title:
            return None
        with self.ws.session() as session:
            if self.ws.epoch != workspace_epoch:
                raise UserError("会话所属项目已切换", "workspace_changed", 409)
            row = self._session(session, session_id)
            if row.data.get("title_source") == "manual" and (
                manual_revision is None or row.data.get("updated_at") != manual_revision
            ):
                return None
            stamp = now()
            row.data = row.data | {"title": title, "title_source": "auto", "updated_at": stamp}
            row.name, row.updated_at = title, stamp
            session.add(RunEvent(data={
                "schema_version": 1, "at": stamp, "workspace_id": self.ws.binding()["workspace_id"],
                "conversation_id": session_id, "type": "session.updated", "payload": row.data,
            }))
            return row.data
