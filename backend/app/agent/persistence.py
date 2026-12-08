from __future__ import annotations

import asyncio
import copy
import json
import threading
from dataclasses import replace
from pathlib import Path

from pydantic import ValidationError
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai_harness.step_persistence import FileStepStore
from pydantic_ai_harness.step_persistence._store import (
    _STRING_ADAPTER,
    _event_from_dict,
    _event_to_dict,
    _load_json_object,
    _retained_seqs,
    _snapshot_fields_ok,
    _snapshot_state,
    _tool_effect_from_dict,
)

from ..core import Settings, UserError
from .protocol_context import save_protocol_context
from .thinking_filter import public_text


def _file_signature(path: Path) -> tuple[int, int, int, int, int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class _LedgerIndex:
    """Discardable index; the complete JSONL ledger remains authoritative on disk."""

    def __init__(self, path: Path, decode, key):
        self.path, self.decode, self.key = path, decode, key
        self.signature = None
        self.loaded = False
        self.rows: list = []
        self.latest: dict = {}

    def load(self) -> None:
        signature = _file_signature(self.path)
        if self.loaded and signature == self.signature:
            return
        rows = []
        if signature is not None:
            for raw in self.path.read_text(encoding="utf-8").splitlines():
                if raw.strip():
                    rows.append(self.decode(_load_json_object(raw)))
        # An external write during a read must not turn a partial view into a cache hit.
        after = _file_signature(self.path)
        self.loaded = signature == after
        self.signature, self.rows = after, rows
        self.latest = {self.key(row): row for row in rows}

    def invalidate(self) -> None:
        # An append's final size cannot prove that another writer left the prefix
        # unchanged. Re-read disk before making any subsequent replay decision.
        self.loaded = False
        self.signature = None
        self.rows = []
        self.latest = {}


class ApplicationStepStore(FileStepStore):
    """Keep SDK checkpoints per workspace and mirror settled history to application storage."""

    def __init__(self, directory, repository, check_binding, settings: Settings | None = None):
        super().__init__(directory, max_snapshots_per_run=100)
        self.repository = repository
        self.check_binding = check_binding
        self.settings = settings
        # FileStepStore dispatches append/read operations to independent worker threads.
        # Windows append handles can overwrite concurrent JSONL records; readers must
        # share the writer boundary, including the private/public checkpoint pair.
        self._file_lock = threading.RLock()
        self._checkpoint_lock = asyncio.Lock()
        self._event_indexes: dict[str, _LedgerIndex] = {}
        self._effect_indexes: dict[str, _LedgerIndex] = {}
        self._snapshot_metadata_cache: dict[Path, tuple[tuple, object, str | None]] = {}

    def _events_index(self, run_id: str) -> _LedgerIndex:
        if run_id not in self._event_indexes:
            self._event_indexes[run_id] = _LedgerIndex(
                self._run_dir(run_id) / "events.jsonl", _event_from_dict, lambda row: row.idempotency_key,
            )
        return self._event_indexes[run_id]

    def _effects_index(self, run_id: str) -> _LedgerIndex:
        if run_id not in self._effect_indexes:
            self._effect_indexes[run_id] = _LedgerIndex(
                self._run_dir(run_id) / "tool_effects.jsonl", _tool_effect_from_dict, lambda row: row.tool_call_id,
            )
        return self._effect_indexes[run_id]

    async def append_event(self, event):
        self.check_binding()
        if event.error:
            event = replace(event, error="execution_failed")
        await super().append_event(event)

    def _sync_append_event(self, event):
        with self._file_lock:
            index = self._events_index(event.run_id)
            if event.idempotency_key is not None:
                try:
                    index.load()
                except (ValidationError, ValueError) as error:
                    raise UserError("本地执行记录损坏，原始记录已保留", "agent_checkpoint_corrupt", 409) from error
                if event.idempotency_key in index.latest:
                    return
            index.invalidate()
            encoded = json.dumps(_event_to_dict(event))
            index.path.parent.mkdir(parents=True, exist_ok=True)
            with index.path.open("a", encoding="utf-8") as stream:
                stream.write(encoded + "\n")

    def _sync_list_events(self, run_id):
        with self._file_lock:
            try:
                index = self._events_index(run_id)
                index.load()
                return copy.deepcopy(index.rows)
            except (ValidationError, ValueError) as error:
                raise UserError("本地执行记录损坏，原始记录已保留", "agent_checkpoint_corrupt", 409) from error

    def _sync_record_tool_effect(self, record):
        with self._file_lock:
            index = self._effects_index(record.run_id)
            index.invalidate()
            super()._sync_record_tool_effect(record)

    def _sync_get_tool_effect(self, run_id, tool_call_id):
        with self._file_lock:
            try:
                index = self._effects_index(run_id)
                index.load()
                return copy.deepcopy(index.latest.get(tool_call_id))
            except (ValidationError, ValueError) as error:
                raise UserError("本地执行记录损坏，原始记录已保留", "agent_checkpoint_corrupt", 409) from error

    def _sync_list_unresolved_tool_effects(self, run_id):
        with self._file_lock:
            try:
                index = self._effects_index(run_id)
                index.load()
                return copy.deepcopy([record for record in index.latest.values() if record.status == "started"])
            except (ValidationError, ValueError) as error:
                raise UserError("本地执行记录损坏，原始记录已保留", "agent_checkpoint_corrupt", 409) from error

    def _sync_save_snapshot(self, snapshot, messages_json):
        with self._file_lock:
            return super()._sync_save_snapshot(snapshot, messages_json)

    def _snapshot_metadata(self, path: Path) -> tuple[object, str | None]:
        signature = _file_signature(path)
        if signature is None:
            raise FileNotFoundError(path)
        cached = self._snapshot_metadata_cache.get(path)
        if cached is not None and cached[0] == signature:
            return cached[1], cached[2]
        data = _load_json_object(path.read_text(encoding="utf-8"))
        saved_key = data.get("idempotency_key")
        try:
            state = _snapshot_state(data.get("state")) if _snapshot_fields_ok(data) else None
        except (ValueError, ValidationError):
            state = None
        # Retain metadata, never a second in-memory copy of the message history.
        if _file_signature(path) == signature:
            self._snapshot_metadata_cache[path] = (signature, saved_key, state)
        return saved_key, state

    def _snapshot_key_saved(self, key_path: Path, snap_dir: Path, key: str) -> bool:
        # The SDK scans every full message snapshot for each new key. Keep its crash
        # recovery check, but parse only new/replaced files after checking their signatures.
        if key_path.exists():
            recorded = {_STRING_ADAPTER.validate_json(raw)
                        for raw in key_path.read_text(encoding="utf-8").splitlines() if raw.strip()}
            if key in recorded:
                return True
        found = False
        for path in snap_dir.glob("*.json"):
            try:
                saved_key, _state = self._snapshot_metadata(path)
                found = found or saved_key == key
            except (FileNotFoundError, ValueError, ValidationError):
                continue
        return found

    def _sync_prune_snapshots(self, snap_dir: Path) -> None:
        if self._max_snapshots_per_run is None:
            return
        paths_by_seq, entries = {}, []
        existing = set(snap_dir.glob("*.json"))
        for path in existing:
            try:
                seq = int(path.stem)
                _key, state = self._snapshot_metadata(path)
            except (FileNotFoundError, ValueError, ValidationError):
                continue
            if state is not None:
                entries.append((seq, state))
                paths_by_seq[seq] = path
        if len(entries) > self._max_snapshots_per_run:
            retained = _retained_seqs(entries, self._max_snapshots_per_run)
            for seq, path in paths_by_seq.items():
                if seq not in retained:
                    path.unlink(missing_ok=True)
                    existing.discard(path)
        for path in list(self._snapshot_metadata_cache):
            if path.parent == snap_dir and path not in existing:
                del self._snapshot_metadata_cache[path]

    async def save_snapshot(self, snapshot):
        async with self._checkpoint_lock:
            # Cancellation must not split the encrypted file and public database checkpoint.
            saving = asyncio.create_task(self._save_application_snapshot(snapshot))
            try:
                await asyncio.shield(saving)
            except asyncio.CancelledError:
                await saving
                raise

    async def _save_application_snapshot(self, snapshot):
        self.check_binding()
        public = public_history(snapshot.messages)
        protected = self.settings is not None and save_protocol_context(
            self.repository.ws.require(), snapshot.run_id, snapshot.messages, public,
            self.repository.get_run(snapshot.run_id)["model_snapshot"], settings=self.settings,
        )
        if protected:
            self.repository.update_run(snapshot.run_id, provider_context_required=True)
        snapshot = replace(snapshot, messages=public)
        await super().save_snapshot(snapshot)
        self.repository.save_messages(
            snapshot.run_id, "pydantic-ai/2.68.0", json.loads(
                ModelMessagesTypeAdapter.dump_json(snapshot.messages)
            ),
        )


def public_history(messages):
    """Preserve tool history while keeping private continuation data out of public checkpoints."""
    return [replace(message, parts=[
        _public_part(part)
        for part in message.parts if not isinstance(part, ThinkingPart)
    ]) for message in messages]


def _public_part(part):
    if isinstance(part, TextPart):
        part = replace(part, content=public_text(part.content))
    details = getattr(part, "provider_details", None)
    if details and "thought_signature" in details:
        part = replace(part, provider_details={key: value for key, value in details.items()
                                               if key != "thought_signature"} or None)
    return part


def portable_history(messages):
    history = []
    for message in messages:
        if isinstance(message, ModelRequest):
            parts = []
            for part in message.parts:
                if isinstance(part, UserPromptPart):
                    text = part.content if isinstance(part.content, str) else "\n".join(
                        item for item in part.content if isinstance(item, str)
                    )
                    if text:
                        parts.append(UserPromptPart(content=text))
            if parts:
                history.append(ModelRequest(parts=parts))
        elif isinstance(message, ModelResponse):
            replies = [TextPart(content=part.content) for part in message.parts if isinstance(part, TextPart) and part.content]
            if replies:
                history.append(ModelResponse(parts=replies))
    return history


def strip_vision_parts(messages):
    """Strip multimodal BinaryContent parts from restored history when the active model has
    `supports_vision=False`, preventing non-vision OpenAI-compatible servers from failing with HTTP 400."""
    from pydantic_ai.messages import BinaryContent, ImageUrl

    note = "[图像二进制输入已省略：当前模型未开启视觉输入]"

    def multimodal(item) -> bool:
        return isinstance(item, (BinaryContent, ImageUrl))

    cleaned = []
    for message in messages:
        if not isinstance(message, ModelRequest):
            cleaned.append(message)
            continue
        changed = False
        new_parts = []
        for part in message.parts:
            if isinstance(part, UserPromptPart) and isinstance(part.content, (list, tuple)):
                if any(multimodal(item) for item in part.content):
                    changed = True
                    kept_text = [item for item in part.content if isinstance(item, str) and item.strip()]
                    merged = "\n".join([*kept_text, note]) if kept_text else note
                    new_parts.append(replace(part, content=merged))
                    continue
            elif isinstance(part, ToolReturnPart):
                content = part.content
                if multimodal(content):
                    changed = True
                    new_parts.append(replace(part, content=note))
                    continue
                if isinstance(content, (list, tuple)) and any(multimodal(item) for item in content):
                    changed = True
                    new_parts.append(replace(part, content=[note if multimodal(item) else item for item in content]))
                    continue
            new_parts.append(part)
        cleaned.append(replace(message, parts=new_parts) if changed else message)
    return cleaned


def reconcile_history(messages, jobs: list[dict], predecessor_ids: set[str], *,
                      awaiting: set[str] = frozenset(), declined: set[str] = frozenset(),
                      superseded: set[str] = frozenset()):
    """Resolve orphan tool calls from accepted Jobs; never replay an unknown side effect.

    `awaiting` calls are answered by this run's approval decisions. `declined` calls waited for an
    approval the user left unanswered by sending a new message.
    """
    answered = set(awaiting) | {
        part.tool_call_id for message in messages for part in message.parts
        if isinstance(part, ToolReturnPart)
    }
    returns = []
    for message in messages:
        for part in message.parts:
            if not isinstance(part, ToolCallPart) or part.tool_call_id in answered:
                continue
            job = next((job for job in jobs if any(
                job.get("operation_key") == f"agent:{owner}:{part.tool_call_id}"
                for owner in predecessor_ids
            )), None)
            if part.tool_call_id in declined:
                content = {"status": "not_approved", "replay_allowed": False}
            elif part.tool_call_id in superseded:
                content = {"status": "job_watch_ended", "replay_allowed": False}
            elif job:
                content = {"status": "accepted", "job_id": job["id"], "state": job["state"]}
            else:
                content = {"status": "unknown_after_crash", "replay_allowed": False}
            returns.append(ToolReturnPart(
                tool_name=part.tool_name, tool_call_id=part.tool_call_id, content=content,
            ))
            answered.add(part.tool_call_id)
    if returns:
        return [*messages, ModelRequest(parts=returns)]
    return list(messages)
