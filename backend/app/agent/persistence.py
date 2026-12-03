from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import replace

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

from ..core import Settings, UserError
from .protocol_context import save_protocol_context
from .thinking_filter import public_text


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

    async def append_event(self, event):
        self.check_binding()
        if event.error:
            event = replace(event, error="execution_failed")
        await super().append_event(event)

    def _sync_append_event(self, event):
        with self._file_lock:
            return super()._sync_append_event(event)

    def _sync_list_events(self, run_id):
        with self._file_lock:
            try:
                return super()._sync_list_events(run_id)
            except (ValidationError, ValueError) as error:
                raise UserError("本地执行记录损坏，原始记录已保留", "agent_checkpoint_corrupt", 409) from error

    def _sync_record_tool_effect(self, record):
        with self._file_lock:
            return super()._sync_record_tool_effect(record)

    def _sync_get_tool_effect(self, run_id, tool_call_id):
        with self._file_lock:
            try:
                return super()._sync_get_tool_effect(run_id, tool_call_id)
            except (ValidationError, ValueError) as error:
                raise UserError("本地执行记录损坏，原始记录已保留", "agent_checkpoint_corrupt", 409) from error

    def _sync_list_unresolved_tool_effects(self, run_id):
        with self._file_lock:
            try:
                return super()._sync_list_unresolved_tool_effects(run_id)
            except (ValidationError, ValueError) as error:
                raise UserError("本地执行记录损坏，原始记录已保留", "agent_checkpoint_corrupt", 409) from error

    def _sync_save_snapshot(self, snapshot, messages_json):
        with self._file_lock:
            return super()._sync_save_snapshot(snapshot, messages_json)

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
