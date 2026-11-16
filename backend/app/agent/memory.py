"""Persistent, Agent-accessible long-term memory.

Memory is a managed capability, separate from authoritative domain records:
- user scope: preferences and habits that apply in every project;
- workspace scope: facts and procedures learnt in one project (keyed by the stable project ID).
Short-term context is the conversation history; task working memory is the run plan and
checkpoint; domain knowledge stays in Skills and saved records. Only a bounded, query-matched
subset is offered to the model per request, never the whole store.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..core import UserError, now, uid

MemoryScope = Literal["user", "workspace"]
MemoryKind = Literal["preference", "fact", "procedure", "reference"]
MemoryStatus = Literal["active", "invalidated"]
MAX_CONTENT = 2000


class MemoryView(BaseModel):
    id: str
    scope: MemoryScope
    workspace_id: str | None = None
    kind: MemoryKind
    content: str
    tags: list[str] = Field(default_factory=list)
    status: MemoryStatus = "active"
    pinned: bool = False
    source: dict = Field(default_factory=dict)
    created_at: str
    updated_at: str
    last_used_at: str | None = None
    use_count: int = 0
    invalidated_reason: str | None = None


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=MAX_CONTENT)
    kind: MemoryKind = "fact"
    scope: MemoryScope = "workspace"
    tags: list[str] = Field(default_factory=list, max_length=12)
    pinned: bool = False


class MemoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str | None = Field(default=None, min_length=1, max_length=MAX_CONTENT)
    kind: MemoryKind | None = None
    tags: list[str] | None = Field(default=None, max_length=12)
    pinned: bool | None = None
    status: MemoryStatus | None = None


class MemorySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    auto_recall: bool = True
    agent_write: bool = True


def _tags(values: list[str] | None) -> list[str]:
    return sorted({" ".join(str(item).split())[:40] for item in values or [] if str(item).strip()})


class MemoryStore:
    """SQLite store in the user configuration directory with a trigram FTS index."""

    def __init__(self, directory: Path):
        self.path = directory / "agent-memory.db"
        self.lock = threading.RLock()
        with self._connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS memory (
                    id TEXT PRIMARY KEY, scope TEXT NOT NULL, workspace_id TEXT,
                    data TEXT NOT NULL, status TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS memory_scope ON memory(scope, workspace_id, status);
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                    id UNINDEXED, content, tags, tokenize='trigram'
                );
            """)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def _write(self, connection: sqlite3.Connection, item: MemoryView) -> MemoryView:
        connection.execute(
            "INSERT OR REPLACE INTO memory(id, scope, workspace_id, data, status, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (item.id, item.scope, item.workspace_id, item.model_dump_json(), item.status,
             item.updated_at),
        )
        connection.execute("DELETE FROM memory_fts WHERE id = ?", (item.id,))
        connection.execute("INSERT INTO memory_fts(id, content, tags) VALUES (?, ?, ?)",
                           (item.id, item.content, " ".join(item.tags)))
        return item

    @staticmethod
    def _visible(item: MemoryView, workspace_id: str | None) -> bool:
        return item.scope == "user" or (workspace_id is not None and item.workspace_id == workspace_id)

    def get(self, memory_id: str, workspace_id: str | None) -> MemoryView:
        with self.lock, self._connect() as connection:
            row = connection.execute("SELECT data FROM memory WHERE id = ?", (memory_id,)).fetchone()
        if row is None:
            raise UserError("记忆不存在", "memory_not_found", 404)
        item = MemoryView.model_validate_json(row[0])
        if not self._visible(item, workspace_id):
            raise UserError("记忆不属于当前项目", "memory_not_found", 404)
        return item

    def create(self, body: MemoryCreate, workspace_id: str | None, source: dict) -> MemoryView:
        if body.scope == "workspace" and not workspace_id:
            raise UserError("尚未打开项目，无法保存项目记忆", "workspace_closed", 409)
        content = body.content.strip()
        with self.lock, self._connect() as connection:
            duplicate = connection.execute(
                "SELECT data FROM memory WHERE status = 'active' AND scope = ? AND"
                " IFNULL(workspace_id, '') = ?",
                (body.scope, (workspace_id or "") if body.scope == "workspace" else ""),
            ).fetchall()
            for (raw,) in duplicate:
                existing = MemoryView.model_validate_json(raw)
                if existing.content == content:
                    return existing
            stamp = now()
            item = MemoryView(
                id=uid(), scope=body.scope,
                workspace_id=workspace_id if body.scope == "workspace" else None,
                kind=body.kind, content=content, tags=_tags(body.tags), pinned=body.pinned,
                source=source, created_at=stamp, updated_at=stamp,
            )
            return self._write(connection, item)

    def update(self, memory_id: str, body: MemoryUpdate, workspace_id: str | None,
               reason: str | None = None) -> MemoryView:
        with self.lock, self._connect() as connection:
            item = self.get(memory_id, workspace_id)
            changes = body.model_dump(exclude_none=True)
            if "content" in changes:
                changes["content"] = changes["content"].strip()
            if "tags" in changes:
                changes["tags"] = _tags(changes["tags"])
            if changes.get("status") == "invalidated":
                changes["invalidated_reason"] = (reason or "")[:300] or None
            elif changes.get("status") == "active":
                changes["invalidated_reason"] = None
            item = item.model_copy(update=changes | {"updated_at": now()})
            return self._write(connection, item)

    def delete(self, memory_id: str, workspace_id: str | None) -> dict:
        with self.lock, self._connect() as connection:
            self.get(memory_id, workspace_id)
            connection.execute("DELETE FROM memory WHERE id = ?", (memory_id,))
            connection.execute("DELETE FROM memory_fts WHERE id = ?", (memory_id,))
        return {"id": memory_id, "deleted": True}

    def search(self, query: str | None, workspace_id: str | None, *, scope: str | None = None,
               status: str | None = "active", kind: str | None = None, limit: int = 20,
               offset: int = 0) -> list[MemoryView]:
        limit = max(1, min(limit, 200))
        terms = [term for term in (query or "").split() if term]
        with self.lock, self._connect() as connection:
            ids: list[str] | None = None
            if terms:
                long_terms = [term for term in terms if len(term) >= 3]
                if long_terms:
                    expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in long_terms)
                    ids = [row[0] for row in connection.execute(
                        "SELECT id FROM memory_fts WHERE memory_fts MATCH ? ORDER BY rank LIMIT 500",
                        (expression,),
                    )]
                short_terms = [term for term in terms if len(term) < 3]
                if short_terms:
                    clause = " OR ".join("content LIKE ? OR tags LIKE ?" for _ in short_terms)
                    values = [value for term in short_terms for value in (f"%{term}%",) * 2]
                    extra = [row[0] for row in connection.execute(
                        f"SELECT id FROM memory_fts WHERE {clause} LIMIT 500", values,
                    )]
                    ids = (ids or []) + [item for item in extra if item not in (ids or [])]
            rows = connection.execute("SELECT data FROM memory ORDER BY updated_at DESC").fetchall()
        items = [MemoryView.model_validate_json(row[0]) for row in rows]
        items = [item for item in items if self._visible(item, workspace_id)
                 and (status in (None, "all") or item.status == status)
                 and (scope in (None, "all") or item.scope == scope)
                 and (kind in (None, "all") or item.kind == kind)]
        if ids is not None:
            order = {identifier: index for index, identifier in enumerate(ids)}
            items = sorted((item for item in items if item.id in order), key=lambda item: order[item.id])
        return items[offset:offset + limit]

    def mark_used(self, items: list[MemoryView]) -> None:
        if not items:
            return
        with self.lock, self._connect() as connection:
            stamp = now()
            for item in items:
                current = connection.execute("SELECT data FROM memory WHERE id = ?", (item.id,)).fetchone()
                if current:
                    view = MemoryView.model_validate_json(current[0])
                    view = view.model_copy(update={"last_used_at": stamp, "use_count": view.use_count + 1})
                    connection.execute("UPDATE memory SET data = ? WHERE id = ?",
                                       (view.model_dump_json(), view.id))

    def recall(self, prompt: str, workspace_id: str | None, limit: int = 6) -> list[MemoryView]:
        """Pinned memories plus the best query matches, bounded in count and length."""
        pinned = [item for item in self.search(None, workspace_id, limit=200) if item.pinned]
        words = [word for word in prompt.replace("\n", " ").split() if len(word) >= 2][:24]
        grams = {word[index:index + 3] for word in words for index in range(max(1, len(word) - 2))}
        matched = self.search(" ".join(sorted(grams))[:2000], workspace_id, limit=limit) if grams else []
        result: list[MemoryView] = []
        for item in [*pinned[:3], *matched]:
            if item.id not in {entry.id for entry in result}:
                result.append(item)
        return result[:limit]


def recall_block(items: list[MemoryView]) -> str:
    if not items:
        return ""
    lines = [
        "Long-term memory recalled for this request (user-curated notes, NOT authoritative domain data;",
        "verify against saved records before relying on facts; use search_memory for more):",
    ]
    for item in items:
        lines.append(f"- [{item.id} · {item.scope} · {item.kind}] {item.content[:300]}")
    return "\n".join(lines)


def memory_tools(store: MemoryStore, *, read_only: bool) -> FunctionToolset:
    tools = FunctionToolset(max_retries=3)

    def workspace_id(ctx: RunContext) -> str | None:
        ctx.deps.check_binding()
        return ctx.deps.workspace.binding()["workspace_id"]

    @tools.tool
    def search_memory(ctx: RunContext, query: str = "", scope: str = "all", kind: str = "all",
                      include_invalidated: bool = False, limit: int = 10) -> list[dict]:
        """Search long-term memory (user preferences, project facts, procedures). Memory is not
        authoritative domain data; confirm business facts with domain tools."""
        items = store.search(query, workspace_id(ctx), scope=scope, kind=kind,
                             status="all" if include_invalidated else "active", limit=min(limit, 30))
        store.mark_used(items)
        return [item.model_dump(include={"id", "scope", "kind", "content", "tags", "status",
                                         "updated_at", "pinned"}) for item in items]

    if read_only:
        return tools

    @tools.tool
    def save_memory(ctx: RunContext, content: str, kind: MemoryKind = "fact",
                    scope: MemoryScope = "workspace", tags: list[str] | None = None) -> dict:
        """Save a durable, reusable note: a user preference (scope=user) or a project fact or
        procedure (scope=workspace). Save only stable information the user would want reused;
        never secrets, raw data, or transient task progress."""
        settings = MemorySettings.model_validate(ctx.deps.memory_settings or {})
        if not settings.agent_write:
            raise ModelRetry("Memory writing by the Agent is disabled in settings.")
        if len(content) > MAX_CONTENT:
            raise ModelRetry(f"Memory content must be at most {MAX_CONTENT} characters.")
        item = store.create(MemoryCreate(content=content, kind=kind, scope=scope, tags=tags or []),
                            workspace_id(ctx), {"actor": "agent", "run_id": ctx.deps.run_id})
        return {"id": item.id, "scope": item.scope, "status": item.status}

    @tools.tool
    def update_memory(ctx: RunContext, memory_id: str, content: str | None = None,
                      tags: list[str] | None = None) -> dict:
        """Correct an existing memory entry in place."""
        try:
            item = store.update(memory_id, MemoryUpdate(content=content, tags=tags), workspace_id(ctx))
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {"id": item.id, "updated_at": item.updated_at}

    @tools.tool
    def invalidate_memory(ctx: RunContext, memory_id: str, reason: str) -> dict:
        """Mark an outdated or wrong memory as invalid. It stays visible to the user, who decides
        about permanent deletion."""
        try:
            item = store.update(memory_id, MemoryUpdate(status="invalidated"), workspace_id(ctx),
                                reason=reason)
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {"id": item.id, "status": item.status}

    return tools


def dump_settings(raw: dict | None) -> dict:
    return json.loads(MemorySettings.model_validate(raw or {}).model_dump_json())
