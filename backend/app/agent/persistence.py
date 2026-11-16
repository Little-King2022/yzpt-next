from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import replace

from pydantic import ValidationError
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai_harness.step_persistence import FileStepStore

from ..core import UserError
from .protocol_context import save_protocol_context


class ApplicationStepStore(FileStepStore):
    """Keep SDK checkpoints per workspace and mirror settled history to application storage."""

    def __init__(self, directory, repository, check_binding):
        super().__init__(directory, max_snapshots_per_run=100)
        self.repository = repository
        self.check_binding = check_binding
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
            await self._save_application_snapshot(snapshot)

    async def _save_application_snapshot(self, snapshot):
        self.check_binding()
        public = public_history(snapshot.messages)
        protected = save_protocol_context(
            self.repository.ws.require(), snapshot.run_id, snapshot.messages, public,
            self.repository.get_run(snapshot.run_id)["model_snapshot"],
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
    """Preserve resumable tool history without persisting provider reasoning text."""
    return [replace(message, parts=[part for part in message.parts if not isinstance(part, ThinkingPart)])
            for message in messages]


def reconcile_history(messages, jobs: list[dict], predecessor_ids: set[str]):
    """Resolve orphan tool calls from accepted Jobs; never replay an unknown side effect."""
    answered = {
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
            content = ({"status": "accepted", "job_id": job["id"], "state": job["state"]}
                       if job else {"status": "unknown_after_crash", "replay_allowed": False})
            returns.append(ToolReturnPart(
                tool_name=part.tool_name, tool_call_id=part.tool_call_id, content=content,
            ))
            answered.add(part.tool_call_id)
    if returns:
        return [*messages, ModelRequest(parts=returns)]
    return list(messages)
