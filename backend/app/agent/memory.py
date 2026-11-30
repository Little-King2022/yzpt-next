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

from loguru import logger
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
    workspace_name: str | None = None
    experiment_name: str | None = None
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
    target_workspace_id: str | None = Field(default=None, max_length=128)
    workspace_name: str | None = Field(default=None, max_length=120)
    experiment_name: str | None = Field(default=None, max_length=120)
    tags: list[str] = Field(default_factory=list, max_length=12)
    pinned: bool = False


class MemoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str | None = Field(default=None, min_length=1, max_length=MAX_CONTENT)
    kind: MemoryKind | None = None
    tags: list[str] | None = Field(default=None, max_length=12)
    pinned: bool | None = None
    status: MemoryStatus | None = None
    workspace_name: str | None = Field(default=None, max_length=120)
    experiment_name: str | None = Field(default=None, max_length=120)


class MemorySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    auto_recall: bool = True
    agent_write: bool = True


def _tags(values: list[str] | None) -> list[str]:
    return sorted({" ".join(str(item).split())[:40] for item in values or [] if str(item).strip()})


MEMORY_PROTOCOL = """Long-term memory (search_memory, save_memory, update_memory, invalidate_memory,
restore_memory):
- scope=user is global: the user's preferences, habits, language and reporting style, valid in
  every project. scope=workspace belongs to the open project only: its conventions, coordinate
  systems, naming rules, trait choices, confirmed procedures and decisions.
- Save when the user asks you to remember something, states a lasting preference or rule
  ("always", "from now on", "以后", "记住", "不要再"), corrects you in a way that should persist, or a
  project convention is confirmed. Call save_memory in that same turn, before the final answer,
  then say briefly what was saved and in which scope.
- Search before saving: if a similar entry exists, call update_memory (or invalidate_memory when it
  is now wrong) instead of adding a duplicate. To undo an invalidation call restore_memory on the
  same entry (found with search_memory include_invalidated=true); never re-create it. When a task depends on earlier preferences or
  project conventions, call search_memory first.
- One short self-contained fact per entry. Never store secrets, raw data, measurements, or
  transient task progress."""

REMEMBER_CUES = ("记住", "记下", "请记", "别忘", "不要忘", "以后", "今后", "下次", "从现在起", "每次都",
                 "总是", "永远", "不要再", "别再", "remember", "from now on", "always ", "never ",
                 "next time", "don't forget", "do not forget")


def remember_cue(prompt: str) -> bool:
    lowered = prompt.lower()
    return any(cue in lowered for cue in REMEMBER_CUES)


def memory_guide(
    settings: MemorySettings, *, read_only: bool, prompt: str, cross_project: bool = False,
) -> str:
    if not settings.enabled:
        return ""
    if read_only or not settings.agent_write:
        return ("Long-term memory is read-only in this run: use search_memory to read user and "
                "project notes; do not claim that anything was saved.")
    guide = MEMORY_PROTOCOL
    if cross_project:
        guide += (
            "\nAs the global Personal Bot, search_memory(scope='all') searches across user preferences "
            "AND all breeding projects/experiments. Use scope='user' for personal habits and cross-project "
            "insights, or scope='workspace' with target_workspace_id and workspace_name for one project."
        )
    if remember_cue(prompt):
        guide += ("\nThe user's request contains a remember/lasting-rule cue. If it states a durable "
                  "preference, rule or fact, call save_memory for it now (search_memory first to "
                  "avoid duplicates), and confirm what was saved.")
    return guide


class MemoryStore:
    """SQLite store in the user configuration directory with a trigram FTS index.

    The database is authoritative. Readable Markdown mirrors are regenerated on every change:
    ``memory/user.md`` (global), ``memory/workspaces/<workspace_id>.md`` (one project), and
    ``bot/MEMORY.md`` (consolidated cross-project summary for the Personal Bot).
    """

    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "agent-memory.db"
        self.files = directory / "memory"
        self.bot_memory_path = directory / "bot" / "MEMORY.md"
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
        extra = " ".join(part for part in (item.workspace_name, item.experiment_name) if part)
        connection.execute("INSERT INTO memory_fts(id, content, tags) VALUES (?, ?, ?)",
                           (item.id, item.content, (" ".join(item.tags) + " " + extra).strip()))
        return item

    @staticmethod
    def _visible(
        item: MemoryView, workspace_id: str | None, *, allow_all_workspaces: bool = False,
    ) -> bool:
        if allow_all_workspaces:
            return True
        return item.scope == "user" or (workspace_id is not None and item.workspace_id == workspace_id)

    def mirror_path(self, scope: str, workspace_id: str | None) -> Path:
        if scope == "user":
            return self.files / "user.md"
        return self.files / "workspaces" / f"{workspace_id}.md"

    def sync_bot_mirror(self) -> None:
        """Regenerate ``bot/MEMORY.md`` across global and project scopes; never fails caller."""
        try:
            with self.lock, self._connect() as connection:
                rows = connection.execute(
                    "SELECT data FROM memory WHERE status = 'active' ORDER BY updated_at DESC LIMIT 300",
                ).fetchall()
            items = [MemoryView.model_validate_json(row[0]) for row in rows]
            lines = [
                "# MEMORY — 全局与跨项目长期记忆镜像",
                "",
                "<!-- Generated from agent-memory.db; edit via Memory Manager or Bot memory tools. -->",
            ]
            user_items = [item for item in items if item.scope == "user"]
            if user_items:
                lines += ["", "## 个人偏好与跨项目经验 (user)"]
                for item in user_items:
                    marks = (" [pinned]" if item.pinned else "") + (
                        f" #{' #'.join(item.tags)}" if item.tags else "")
                    exp = f" [{item.experiment_name}]" if item.experiment_name else ""
                    lines.append(f"- [{item.kind}]{exp} {item.content.replace(chr(10), ' ')}{marks} ({item.id})")
            project_items = [item for item in items if item.scope == "workspace"]
            by_ws: dict[str, list[MemoryView]] = {}
            for item in project_items:
                key = item.workspace_name or item.workspace_id or "unknown"
                by_ws.setdefault(key, []).append(item)
            for label, group in sorted(by_ws.items()):
                lines += ["", f"## 项目记忆：{label}"]
                for item in group:
                    marks = (" [pinned]" if item.pinned else "") + (
                        f" #{' #'.join(item.tags)}" if item.tags else "")
                    exp = f" [{item.experiment_name}]" if item.experiment_name else ""
                    lines.append(f"- [{item.kind}]{exp} {item.content.replace(chr(10), ' ')}{marks} ({item.id})")
            self.bot_memory_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.bot_memory_path.with_suffix(".md.tmp")
            temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
            temporary.replace(self.bot_memory_path)
        except Exception as error:
            logger.warning("Bot memory mirror skipped ({})", type(error).__name__)

    def sync_files(self, scope: str, workspace_id: str | None) -> None:
        """Regenerate the Markdown mirror of one scope; never fails the caller."""
        try:
            if scope != "workspace" or workspace_id:
                with self.lock, self._connect() as connection:
                    rows = connection.execute(
                        "SELECT data FROM memory WHERE status = 'active' AND scope = ?"
                        " AND IFNULL(workspace_id, '') = ? ORDER BY updated_at",
                        (scope, (workspace_id or "") if scope == "workspace" else ""),
                    ).fetchall()
                items = [MemoryView.model_validate_json(row[0]) for row in rows]
                title = "Global memory" if scope == "user" else f"Project memory ({workspace_id})"
                lines = [f"# {title}", "",
                         "<!-- Generated from agent-memory.db; change entries in the app or with the "
                         "memory tools, not here. -->"]
                for kind in ("preference", "fact", "procedure", "reference"):
                    group = [item for item in items if item.kind == kind]
                    if not group:
                        continue
                    lines += ["", f"## {kind}"]
                    for item in group:
                        marks = (" [pinned]" if item.pinned else "") + (
                            f" #{' #'.join(item.tags)}" if item.tags else "")
                        lines.append(f"- {item.content.replace(chr(10), ' ')}{marks} ({item.id})")
                target = self.mirror_path(scope, workspace_id)
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_suffix(".md.tmp")
                temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
                temporary.replace(target)
        except Exception as error:  # The mirror is a convenience copy, never a reason to fail.
            logger.warning("Memory mirror skipped ({})", type(error).__name__)
        self.sync_bot_mirror()

    def get(
        self, memory_id: str, workspace_id: str | None, *, allow_all_workspaces: bool = False,
    ) -> MemoryView:
        with self.lock, self._connect() as connection:
            row = connection.execute("SELECT data FROM memory WHERE id = ?", (memory_id,)).fetchone()
        if row is None:
            raise UserError("记忆不存在", "memory_not_found", 404)
        item = MemoryView.model_validate_json(row[0])
        if not self._visible(item, workspace_id, allow_all_workspaces=allow_all_workspaces):
            raise UserError("记忆不属于当前项目", "memory_not_found", 404)
        return item

    def create(self, body: MemoryCreate, workspace_id: str | None, source: dict) -> MemoryView:
        target_ws = body.target_workspace_id or workspace_id
        if body.scope == "workspace" and not target_ws:
            raise UserError("尚未打开项目，无法保存项目记忆", "workspace_closed", 409)
        content = body.content.strip()
        with self.lock, self._connect() as connection:
            duplicate = connection.execute(
                "SELECT data FROM memory WHERE status = 'active' AND scope = ? AND"
                " IFNULL(workspace_id, '') = ?",
                (body.scope, (target_ws or "") if body.scope == "workspace" else ""),
            ).fetchall()
            for (raw,) in duplicate:
                existing = MemoryView.model_validate_json(raw)
                if existing.content == content:
                    return existing
            stamp = now()
            item = MemoryView(
                id=uid(), scope=body.scope,
                workspace_id=target_ws if body.scope == "workspace" else None,
                workspace_name=body.workspace_name if body.scope == "workspace" else None,
                experiment_name=body.experiment_name,
                kind=body.kind, content=content, tags=_tags(body.tags), pinned=body.pinned,
                source=source, created_at=stamp, updated_at=stamp,
            )
            self._write(connection, item)
        self.sync_files(item.scope, item.workspace_id)
        return item

    def update(
        self, memory_id: str, body: MemoryUpdate, workspace_id: str | None,
        reason: str | None = None, *, allow_all_workspaces: bool = False,
    ) -> MemoryView:
        with self.lock, self._connect() as connection:
            item = self.get(memory_id, workspace_id, allow_all_workspaces=allow_all_workspaces)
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
            self._write(connection, item)
        self.sync_files(item.scope, item.workspace_id)
        return item

    def delete(
        self, memory_id: str, workspace_id: str | None, *, allow_all_workspaces: bool = False,
    ) -> dict:
        with self.lock, self._connect() as connection:
            item = self.get(memory_id, workspace_id, allow_all_workspaces=allow_all_workspaces)
            connection.execute("DELETE FROM memory WHERE id = ?", (memory_id,))
            connection.execute("DELETE FROM memory_fts WHERE id = ?", (memory_id,))
        self.sync_files(item.scope, item.workspace_id)
        return {"id": memory_id, "deleted": True}

    def search(
        self, query: str | None, workspace_id: str | None, *, scope: str | None = None,
        status: str | None = "active", kind: str | None = None, limit: int = 20,
        offset: int = 0, allow_all_workspaces: bool = False,
        filter_workspace_id: str | None = None,
    ) -> list[MemoryView]:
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
        items = [
            item for item in items
            if self._visible(item, workspace_id, allow_all_workspaces=allow_all_workspaces)
            and (not filter_workspace_id or item.workspace_id == filter_workspace_id)
            and (status in (None, "all") or item.status == status)
            and (scope in (None, "all") or item.scope == scope)
            and (kind in (None, "all") or item.kind == kind)
        ]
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

    def recall(
        self, prompt: str, workspace_id: str | None, limit: int = 6,
        *, allow_all_workspaces: bool = False,
    ) -> list[MemoryView]:
        """Pinned memories plus the best query matches, bounded in count and length."""
        pinned = [
            item for item in self.search(
                None, workspace_id, limit=200, allow_all_workspaces=allow_all_workspaces,
            ) if item.pinned
        ]
        words = [word for word in prompt.replace("\n", " ").split() if len(word) >= 2][:24]
        grams = {word[index:index + 3] for word in words for index in range(max(1, len(word) - 2))}
        matched = (
            self.search(
                " ".join(sorted(grams))[:2000], workspace_id, limit=limit,
                allow_all_workspaces=allow_all_workspaces,
            ) if grams else []
        )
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
        origin = item.scope
        if item.workspace_name:
            origin += f":{item.workspace_name}"
        if item.experiment_name:
            origin += f"/{item.experiment_name}"
        lines.append(f"- [{item.id} · {origin} · {item.kind}] {item.content[:300]}")
    return "\n".join(lines)


def memory_tools(
    store: MemoryStore, *, read_only: bool, cross_project: bool = False,
) -> FunctionToolset:
    tools = FunctionToolset(max_retries=3)

    def workspace_id(ctx: RunContext) -> str | None:
        ctx.deps.check_binding()
        if cross_project:
            return None
        return ctx.deps.workspace.binding()["workspace_id"]

    @tools.tool
    def search_memory(
        ctx: RunContext, query: str = "", scope: str = "all", kind: str = "all",
        include_invalidated: bool = False, limit: int = 10,
        target_workspace_id: str | None = None,
    ) -> list[dict]:
        """Search long-term memory. scope: user (global preferences & cross-project insights),
        workspace (project-specific notes) or all; empty query lists recent entries. Memory is not
        authoritative domain data; confirm business facts with domain tools."""
        if scope not in ("all", "user", "workspace"):
            raise ModelRetry("scope must be user, workspace or all.")
        items = store.search(
            query, workspace_id(ctx), scope=scope, kind=kind,
            status="all" if include_invalidated else "active", limit=min(limit, 30),
            allow_all_workspaces=cross_project,
            filter_workspace_id=target_workspace_id if cross_project else None,
        )
        store.mark_used(items)
        return [
            item.model_dump(
                include={
                    "id", "scope", "workspace_id", "workspace_name", "experiment_name",
                    "kind", "content", "tags", "status", "updated_at", "pinned",
                },
                exclude_none=True,
            )
            for item in items
        ]

    if read_only:
        return tools

    @tools.tool
    def save_memory(
        ctx: RunContext, content: str, kind: MemoryKind = "fact",
        scope: MemoryScope | None = None, tags: list[str] | None = None,
        pinned: bool = False, target_workspace_id: str | None = None,
        workspace_name: str | None = None, experiment_name: str | None = None,
    ) -> dict:
        """Save a durable, reusable note: scope=user for global preferences or cross-project/experiment
        insights, scope=workspace for a fact, convention or procedure of one project. One short
        self-contained statement; never secrets, raw data, or transient task progress. Save a
        preference only when the user asks you to remember it or states it as lasting (for example
        "以后", "always", "every time"). An instruction for the current request, such as "全程自主推进"
        or "this run, don't ask me", is not a preference. Search first and use update_memory when a
        similar entry exists. pinned=true is for rules to apply always."""
        settings = MemorySettings.model_validate(ctx.deps.memory_settings or {})
        if not settings.agent_write:
            raise ModelRetry("Memory writing by the Agent is disabled in settings.")
        if len(content) > MAX_CONTENT:
            raise ModelRetry(f"Memory content must be at most {MAX_CONTENT} characters.")
        effective_scope: MemoryScope = scope or ("user" if cross_project and not target_workspace_id else "workspace")
        if cross_project and effective_scope == "workspace" and not target_workspace_id:
            raise ModelRetry(
                "In Personal Bot mode, pass scope='user' for global/cross-project memory, or pass "
                "target_workspace_id (from list_known_projects) for a specific project's memory."
            )
        try:
            item = store.create(
                MemoryCreate(
                    content=content, kind=kind, scope=effective_scope,
                    target_workspace_id=target_workspace_id if cross_project else None,
                    workspace_name=workspace_name, experiment_name=experiment_name,
                    tags=tags or [], pinned=pinned,
                ),
                workspace_id(ctx), {"actor": "agent", "run_id": ctx.deps.run_id},
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {"id": item.id, "scope": item.scope, "kind": item.kind, "status": item.status}

    @tools.tool
    def update_memory(
        ctx: RunContext, memory_id: str, content: str | None = None,
        tags: list[str] | None = None, kind: MemoryKind | None = None,
        pinned: bool | None = None, workspace_name: str | None = None,
        experiment_name: str | None = None,
    ) -> dict:
        """Correct an existing memory entry (user or project scope) in place."""
        settings = MemorySettings.model_validate(ctx.deps.memory_settings or {})
        if not settings.agent_write:
            raise ModelRetry("Memory writing by the Agent is disabled in settings.")
        try:
            item = store.update(
                memory_id,
                MemoryUpdate(
                    content=content, tags=tags, kind=kind, pinned=pinned,
                    workspace_name=workspace_name, experiment_name=experiment_name,
                ),
                workspace_id(ctx),
                allow_all_workspaces=cross_project,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {"id": item.id, "scope": item.scope, "updated_at": item.updated_at}

    @tools.tool
    def invalidate_memory(ctx: RunContext, memory_id: str, reason: str) -> dict:
        """Mark an outdated or wrong memory as invalid. It stays visible to the user, who decides
        about permanent deletion."""
        settings = MemorySettings.model_validate(ctx.deps.memory_settings or {})
        if not settings.agent_write:
            raise ModelRetry("Memory writing by the Agent is disabled in settings.")
        try:
            item = store.update(
                memory_id, MemoryUpdate(status="invalidated"), workspace_id(ctx),
                reason=reason, allow_all_workspaces=cross_project,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {"id": item.id, "status": item.status}

    @tools.tool
    def restore_memory(ctx: RunContext, memory_id: str) -> dict:
        """Re-activate an invalidated memory in place (undo invalidate_memory). Find its id with
        search_memory(include_invalidated=true). Do not create a duplicate entry instead."""
        settings = MemorySettings.model_validate(ctx.deps.memory_settings or {})
        if not settings.agent_write:
            raise ModelRetry("Memory writing by the Agent is disabled in settings.")
        try:
            item = store.update(
                memory_id, MemoryUpdate(status="active"), workspace_id(ctx),
                allow_all_workspaces=cross_project,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {"id": item.id, "status": item.status}

    return tools


def dump_settings(raw: dict | None) -> dict:
    return json.loads(MemorySettings.model_validate(raw or {}).model_dump_json())
