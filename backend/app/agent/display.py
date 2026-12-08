"""Disposable public display checkpoints; durable events remain the source of truth.

The checkpoint is a compact AG-UI initialization sequence, not a second implementation of
the desktop reducer. Only algebraically equivalent consecutive operations are combined.
The client applies its existing reducer once, then subscribes after the atomic cursor.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core import UserError
from ..db import MODEL_FRAME_PENDING, ControlRequest, RunEvent, json_text
from .agui import EVENT_TYPE, TERMINAL, _current, legacy_events
from .public_identifiers import identifiers_requested
from .repository import AgentRepository, payload_hash, visible_runs
from .thinking_filter import PublicTextEvents

DISPLAY_VERSION = 1
logger = logging.getLogger(__name__)


class AgentDisplaySnapshot(BaseModel):
    version: Literal[1] = 1
    workspace_id: str
    workspace_epoch: str
    run_id: str
    cursor: int
    events: list[dict[str, Any]]
    complete: bool


class AgentHistoryMatch(BaseModel):
    run_id: str
    block_id: str
    kind: str
    text: str
    offset: int


class AgentHistorySearch(BaseModel):
    workspace_id: str
    workspace_epoch: str
    query: str
    total: int
    matches: list[AgentHistoryMatch]


def _valid_timestamp(event: dict) -> bool:
    return "timestamp" not in event or (type(event["timestamp"]) in (int, float)
                                        and math.isfinite(event["timestamp"]))


def compact_events(events: list[dict]) -> list[dict]:
    """Coalesce adjacent valid deltas without changing ordering or reducer side effects."""
    result: list[dict] = []
    parts: list[str] = []
    previous_key = None
    for event in events:
        kind = event.get("type")
        identifier = "toolCallId" if kind == "TOOL_CALL_ARGS" else "messageId"
        valid_delta = (kind in {"TEXT_MESSAGE_CONTENT", "REASONING_MESSAGE_CONTENT", "TOOL_CALL_ARGS"}
                       and isinstance(event.get(identifier), str) and event[identifier]
                       and isinstance(event.get("delta"), str) and event["delta"]
                       and _valid_timestamp(event))
        # Transport timestamps are not display state; preserve the first one in each merged
        # operation. Malformed timestamps remain separate so schema errors are never hidden.
        key = {key: value for key, value in event.items() if key not in {"delta", "timestamp"}} if valid_delta else None
        if key is not None and key == previous_key:
            parts.append(event["delta"])
        else:
            if parts:
                result[-1] = result[-1] | {"delta": "".join(parts)}
            result.append(event)
            parts = [event["delta"]] if valid_delta else []
            previous_key = key
    if parts:
        result[-1] = result[-1] | {"delta": "".join(parts)}
    return result


def _public_events(run: dict, records: list[dict], *, legacy: bool) -> tuple[list[dict], int]:
    text_filter = PublicTextEvents(hide_identifiers=(
        not run.get("public_identifiers_filtered") and not identifiers_requested(run.get("prompt", ""))
    ))
    source = (enumerate(legacy_events(run, [row["payload"] for row in records]), start=1)
              if legacy else ((row["event_id"], _current(row["payload"])) for row in records))
    events, cursor = [], 0
    for identifier, event in source:
        # The existing SSE consumer accepts the first public frame for a durable id.
        # In particular, a legacy text-end can flush text and end at the same id.
        # Preserve that behavior rather than silently changing replay semantics here.
        if event is not None:
            public = text_filter.process(event)
            if public:
                events.append(public[0])
                cursor = identifier
    return compact_events(events), cursor


def _cache_path(root: Path, run_id: str) -> Path:
    identifier = hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    return root / "cache" / "agent-display" / f"v{DISPLAY_VERSION}" / f"{identifier}.json"


def _read_cache(path: Path, signature: str) -> AgentDisplaySnapshot | None:
    try:
        value = json.loads(path.read_text("utf-8"))
        if not isinstance(value, dict):
            return None
        if value.get("signature") == signature and value.get("digest") == payload_hash(value["snapshot"]):
            return AgentDisplaySnapshot.model_validate(value["snapshot"])
    except (OSError, ValueError, TypeError, KeyError, ValidationError):
        pass
    return None


def _write_cache(path: Path, signature: str, snapshot: AgentDisplaySnapshot) -> None:
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = snapshot.model_dump(mode="json")
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump({"signature": signature, "digest": payload_hash(data), "snapshot": data},
                      handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, path)
    except OSError:
        # Losing this derived cache must never prevent opening the authoritative history.
        logger.debug("Could not save display checkpoint", exc_info=True)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                logger.debug("Could not remove temporary display checkpoint", exc_info=True)


def display_snapshot(repository: AgentRepository, run_id: str) -> AgentDisplaySnapshot:
    with repository.ws.lock:
        root = repository.ws.require()
        binding = repository.ws.binding()
        # Capture the engine before releasing the workspace lock. Disposing/switching the
        # Workspace does not retarget an already checked-out connection to the next project.
        connection = repository.ws.engine.connect()
    try:
        with Session(connection) as session, session.begin():
            # A separate read transaction uses SQLite WAL without serializing live writers
            # behind Workspace.session's RLock. SELECT alone would not start a sqlite3 tx.
            session.connection().exec_driver_sql("BEGIN")
            run = repository._run(session, run_id).data
            if (run.get("conversation_id") == "bot-heartbeat-internal"
                    or run.get("workspace_id") != binding["workspace_id"]):
                raise UserError("运行记录不存在", "agent_run_not_found", 404)
            kind = json_text(RunEvent.data, "type")
            counts = {name: (count, last) for name, count, last in session.execute(
                select(kind, func.count(), func.max(RunEvent.event_id)).where(
                    RunEvent.run_id == run_id, kind.in_((EVENT_TYPE, MODEL_FRAME_PENDING, "ui.chunk")),
                ).group_by(kind)
            )}
            barrier = session.scalar(select(func.min(RunEvent.event_id)).where(
                RunEvent.run_id == run_id, kind == MODEL_FRAME_PENDING,
            ))
            legacy = EVENT_TYPE not in counts and run["status"] in TERMINAL
            stat = (root / "yzpt.db").stat()
            signature = payload_hash({"version": DISPLAY_VERSION, "root": str(root.resolve()),
                                      "file": [stat.st_dev, stat.st_ino], "run": run,
                                      "counts": counts, "barrier": barrier})
            path = _cache_path(root, run_id)
            cached = _read_cache(path, signature)
            if cached is not None:
                return cached.model_copy(update={"workspace_epoch": binding["workspace_epoch"]})
            filters = [RunEvent.run_id == run_id, kind == ("ui.chunk" if legacy else EVENT_TYPE)]
            if barrier is not None:
                filters.append(RunEvent.event_id < barrier)
            records = [row.data | {"event_id": row.event_id} for row in session.scalars(
                select(RunEvent).where(*filters).order_by(RunEvent.event_id),
            )]
    finally:
        connection.close()
    # CPU projection and disposable disk writes must not hold the workspace writer lock.
    # The captured source and binding are immutable; a concurrent append is read after cursor.
    # Empty legacy runs have no manufactured RUN_STARTED/FINISHED in the SSE route.
    events, cursor = _public_events(run, records, legacy=legacy) if records else ([], 0)
    snapshot = AgentDisplaySnapshot(
        workspace_id=binding["workspace_id"], workspace_epoch=binding["workspace_epoch"],
        run_id=run_id, cursor=cursor, events=events, complete=barrier is None,
    )
    _write_cache(path, signature, snapshot)
    return snapshot


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def search_documents(events: list[dict]) -> list[tuple[str, str, str]]:
    """Build an index of public display text only; this does not initialize UI state."""
    blocks: dict[tuple[str, str], str] = {}
    tools: dict[str, list[str]] = {}
    drafts: dict[str, tuple[str, str]] = {}
    for event in events:
        if not _valid_timestamp(event):
            continue
        kind = event.get("type")
        identifier = str(event.get("messageId", ""))
        if kind == "RUN_STARTED":
            blocks.pop(("error", ""), None)
        elif kind == "SUBAGENT_STARTED":
            key = ("subagent", str(event.get("subagentRunId", "")))
            name = str(event.get("name", ""))
            # The desktop retains duplicate starts as separate visible blocks.
            blocks[key] = blocks[key] + "\n" + name if key in blocks else name
        elif kind == "CUSTOM" and event.get("name") == "yzpt.model_attempt_retracted":
            value = event.get("value")
            identifiers = value.get("messageIds") if isinstance(value, dict) else None
            if isinstance(identifiers, list):
                for identifier in identifiers:
                    if isinstance(identifier, str):
                        blocks.pop(("text", identifier), None)
                        blocks.pop(("reasoning", identifier), None)
        elif kind in {"TEXT_MESSAGE_START", "REASONING_START", "REASONING_MESSAGE_START"}:
            blocks.setdefault(("text" if kind == "TEXT_MESSAGE_START" else "reasoning", identifier), "")
        elif kind in {"TEXT_MESSAGE_CONTENT", "REASONING_MESSAGE_CONTENT"}:
            key = ("text" if kind == "TEXT_MESSAGE_CONTENT" else "reasoning", identifier)
            if key in blocks or key[0] == "text":
                blocks[key] = blocks.get(key, "") + str(event.get("delta", ""))
        elif kind == "TOOL_CALL_START":
            call = str(event.get("toolCallId", ""))
            blocks.setdefault(("tool", call), "")
            tools.setdefault(call, [str(event.get("toolCallName", "")), "", ""])
        elif kind in {"TOOL_CALL_ARGS", "TOOL_CALL_RESULT"}:
            key = ("tool", str(event.get("toolCallId", "")))
            if key[1] in tools:
                if kind == "TOOL_CALL_ARGS":
                    tools[key[1]][1] += str(event.get("delta", ""))
                else:
                    tools[key[1]][2] = _text(event.get("content", ""))
            if kind == "TOOL_CALL_RESULT":
                for draft, (call, _) in list(drafts.items()):
                    if call == key[1]:
                        drafts.pop(draft)
                        blocks.pop(("surface-draft", draft), None)
        elif kind == "ACTIVITY_SNAPSHOT":
            activity = event.get("activityType")
            content = event.get("content") or {}
            if activity in {"pydantic_ai_tool_availability_delta", "pydantic_ai_model_settings_delta"}:
                continue
            if activity == "yzpt.code_change" and (
                not isinstance(content.get("path"), str) or not isinstance(content.get("diff"), str)
                or (not content["diff"] and content.get("truncated") is not True
                    and not content.get("repair_id") and not content.get("file_action") and content.get("draft_path"))
            ):
                continue
            name = {"openui": "surface", "openui-draft": "surface-draft",
                    "yzpt.code_change": "code-change"}.get(activity, "activity")
            key = (name, identifier)
            if key not in blocks or event.get("replace") is not False or name.startswith("surface"):
                blocks[key] = _text(content)
            if activity == "openui-draft":
                drafts[identifier] = (str(content.get("tool_call_id", "")), str(content.get("target_surface_id", "")))
            if activity == "openui":
                for draft, (_, target) in list(drafts.items()):
                    if target == content.get("surface_id"):
                        drafts.pop(draft)
                        blocks.pop(("surface-draft", draft), None)
        elif kind in {"RUN_FINISHED", "RUN_ERROR"}:
            if kind == "RUN_ERROR":
                blocks[("error", "")] = str(event.get("message", ""))
            for draft in drafts:
                blocks.pop(("surface-draft", draft), None)
            drafts.clear()
    for identifier, values in tools.items():
        blocks[("tool", identifier)] = "\n".join(values)
    return [(kind, identifier, text) for (kind, identifier), text in blocks.items() if text]


def search_history(repository: AgentRepository, session_id: str, query: str, *,
                   limit: int = 100, offset: int = 0) -> AgentHistorySearch:
    query = query.strip()
    if not query or len(query) > 500:
        raise UserError("搜索内容无效", "invalid_history_query", 422)
    limit, offset = max(1, min(limit, 200)), max(0, offset)
    matches: list[AgentHistoryMatch] = []
    total = 0
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    with repository.ws.lock:
        binding = repository.ws.binding()
        with repository.ws.session() as session:
            repository._session_record_exists(session, session_id)
            runs = visible_runs(repository.root_runs(session_id, session))
            if any(run.get("conversation_id") == "bot-heartbeat-internal" for run in runs):
                raise UserError("会话不存在", "conversation_not_found", 404)
            inputs: dict[str, list[dict]] = {}
            if runs:
                for row in session.scalars(select(ControlRequest).where(
                    ControlRequest.run_id.in_([run["id"] for run in runs]),
                )):
                    if (row.data.get("action") == "input"
                            and isinstance((row.data.get("payload") or {}).get("prompt"), str)):
                        inputs.setdefault(row.run_id, []).append(row.data)
    for run in reversed(runs):
        repository.ws.assert_binding(binding)
        snapshot = display_snapshot(repository, run["id"])
        if (snapshot.workspace_id != binding["workspace_id"]
                or snapshot.workspace_epoch != binding["workspace_epoch"]):
            raise UserError("项目已切换，请重新搜索", "workspace_changed", 409)
        documents = [] if run.get("answer_continuation") else [("prompt", "", run.get("prompt", ""))]
        documents += [("input", item["request_id"], str((item.get("payload") or {}).get("prompt", "")))
                      for item in inputs.get(run["id"], [])]
        documents += search_documents(snapshot.events)
        if (run.get("message") and run.get("status") in {
            "failed", "cancelled", "interrupted", "budget_exhausted", "paused",
        } and not any(kind == "error" for kind, _, _ in documents)):
            documents.append(("error", "", str(run["message"])))
        for kind, identifier, text in documents:
            # Case-insensitive matching retains exact offsets even for Unicode expansions.
            for found in pattern.finditer(text):
                if offset <= total < offset + limit:
                    start, end = max(0, found.start() - 60), min(len(text), found.end() + 100)
                    matches.append(AgentHistoryMatch(run_id=run["id"], block_id=identifier,
                                                    kind=kind, text=text[start:end], offset=found.start()))
                total += 1
    repository.ws.assert_binding(binding)
    return AgentHistorySearch(workspace_id=binding["workspace_id"],
                              workspace_epoch=binding["workspace_epoch"], query=query,
                              total=total, matches=matches)
