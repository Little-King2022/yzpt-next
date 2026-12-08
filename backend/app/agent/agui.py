"""AG-UI 1.0 event transport for Agentic runs.

The Harness keeps orchestration. Its native event stream is encoded by Pydantic AI's official
``AGUIEventStream`` and persisted per run, so a client can replay from any cursor after a
reconnect. Application facts that are not model events (plan, sub-agents, OpenUI surfaces) are
added as standard ``STATE_SNAPSHOT``, ``SUBAGENT_*`` and ``ACTIVITY_SNAPSHOT`` events.
Runs recorded before AG-UI support are served by converting their stored UI chunks.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

from ag_ui.core import BaseEvent

from ..db import MODEL_FRAME_PENDING
from .openui_legacy import legacy_activity
from .openui_preview import SurfaceDrafts
from .public_identifiers import identifiers_requested
from .thinking_filter import PublicTextEvents

AG_UI_VERSION = "1.0.0"
EVENT_TYPE = "agui"
REASONING_PREFIXES = ("REASONING_", "THINKING_")


def encode(event: BaseEvent | dict) -> dict:
    if isinstance(event, dict):
        return event
    return event.model_dump(mode="json", by_alias=True, exclude_none=True)


class AguiRecorder:
    """Encodes native Harness events with the official adapter and persists the result."""

    def __init__(self, thread_id: str, run_id: str, persist: Callable[[dict], None], *,
                 show_reasoning: bool, error_message: Callable[[], str], hide_identifiers: bool = False):
        from pydantic_ai.ui.ag_ui import AGUIEventStream

        self.stream = AGUIEventStream(
            run_input=None, ag_ui_version=AG_UI_VERSION, thread_id=thread_id, run_id=run_id,
            include_usage=True,
        )
        self.persist, self.show_reasoning, self.error_message = persist, show_reasoning, error_message
        self.finished = False
        self.text_filter = PublicTextEvents(hide_identifiers=hide_identifiers)
        self.surface_drafts = SurfaceDrafts(run_id, hide_ids=hide_identifiers)

    def record(self, event: BaseEvent | dict) -> None:
        data = encode(event)
        kind = str(data.get("type", ""))
        if kind.startswith(REASONING_PREFIXES) and not self.show_reasoning:
            return
        if kind == "RUN_ERROR":
            # Provider exception text can contain endpoint details; publish the classified message.
            data = data | {"message": self.error_message()}
        if kind in ("RUN_FINISHED", "RUN_ERROR"):
            self.finished = True
        for public_event in self.text_filter.process(data):
            self.persist(public_event)
        if preview := self.surface_drafts.event(data):
            self.persist(preview)

    async def consume(self, native: AsyncIterator[Any]) -> None:
        async for event in self.stream.transform_stream(native):
            self.record(event)


def tee(source: AsyncIterator[Any]) -> tuple[AsyncIterator[Any], AsyncIterator[Any]]:
    """Split one native stream: the primary consumer drives the agent; the secondary is buffered.

    The primary consumer finishes encoding an event before the agent proceeds, so side effects
    persisted by tools (for example OpenUI surfaces) are ordered after the tool-call start.
    """
    queue: asyncio.Queue = asyncio.Queue()
    done = object()

    async def primary() -> AsyncIterator[Any]:
        try:
            async for item in source:
                queue.put_nowait(item)
                yield item
        except BaseException as error:
            queue.put_nowait(("__error__", error))
            raise
        finally:
            queue.put_nowait(done)

    async def secondary() -> AsyncIterator[Any]:
        while True:
            item = await queue.get()
            if item is done:
                return
            if isinstance(item, tuple) and len(item) == 2 and item[0] == "__error__":
                raise item[1]
            yield item

    return primary(), secondary()


def legacy_events(run: dict, chunks: list[dict]) -> list[dict]:
    """Convert stored Vercel UI-message chunks of an older run into AG-UI events."""
    thread, run_id = run["conversation_id"], run["id"]
    events: list[dict] = [{"type": "RUN_STARTED", "threadId": thread, "runId": run_id}]
    open_text: set[str] = set()
    open_tools: set[str] = set()
    finished = False
    for chunk in chunks:
        kind = chunk.get("type")
        if kind == "text-start":
            open_text.add(chunk["id"])
            events.append({"type": "TEXT_MESSAGE_START", "messageId": chunk["id"], "role": "assistant"})
        elif kind == "text-delta" and chunk.get("delta"):
            if chunk["id"] not in open_text:
                open_text.add(chunk["id"])
                events.append({"type": "TEXT_MESSAGE_START", "messageId": chunk["id"], "role": "assistant"})
            events.append({"type": "TEXT_MESSAGE_CONTENT", "messageId": chunk["id"], "delta": chunk["delta"]})
        elif kind == "text-end" and chunk.get("id") in open_text:
            open_text.discard(chunk["id"])
            events.append({"type": "TEXT_MESSAGE_END", "messageId": chunk["id"]})
        elif kind in ("tool-input-start", "tool-input-available"):
            call = chunk["toolCallId"]
            if call not in open_tools:
                open_tools.add(call)
                events.append({"type": "TOOL_CALL_START", "toolCallId": call,
                               "toolCallName": chunk.get("toolName", "")})
            if kind == "tool-input-available":
                events.append({"type": "TOOL_CALL_ARGS", "toolCallId": call,
                               "delta": json.dumps(chunk.get("input", {}), ensure_ascii=False)})
                events.append({"type": "TOOL_CALL_END", "toolCallId": call})
        elif kind in ("tool-output-available", "tool-output-error"):
            call = chunk["toolCallId"]
            if call not in open_tools:
                open_tools.add(call)
                events += [{"type": "TOOL_CALL_START", "toolCallId": call, "toolCallName": ""},
                           {"type": "TOOL_CALL_END", "toolCallId": call}]
            content = chunk.get("output") if kind == "tool-output-available" else {
                "error": chunk.get("errorText", "")}
            events.append({"type": "TOOL_CALL_RESULT", "messageId": "result-" + call, "toolCallId": call,
                           "role": "tool", "content": content if isinstance(content, str)
                           else json.dumps(content, ensure_ascii=False, default=str)})
        elif kind == "error":
            for message in sorted(open_text):
                events.append({"type": "TEXT_MESSAGE_END", "messageId": message})
            open_text.clear()
            events.append({"type": "RUN_ERROR", "message": chunk.get("errorText", "")})
            finished = True
        elif kind == "finish" and not finished:
            for message in sorted(open_text):
                events.append({"type": "TEXT_MESSAGE_END", "messageId": message})
            open_text.clear()
            events.append({"type": "RUN_FINISHED", "threadId": thread, "runId": run_id})
            finished = True
    return events


TERMINAL = {
    "completed", "failed", "cancelled", "interrupted", "budget_exhausted", "paused", "waiting_input",
    "waiting_approval", "waiting_job",
}


async def sse(repository, run_id: str, after: int = 0, *, live_events=None,
              batch_bytes: int = 0) -> AsyncIterator[str]:
    """Replayable SSE: ``id`` is the durable event cursor, ``data`` one AG-UI event."""
    run = repository.get_run(run_id)
    hide_identifiers = not run.get("public_identifiers_filtered") and not identifiers_requested(run.get("prompt", ""))
    has_agui = bool(_events(repository, run_id, 0, EVENT_TYPE, limit=1))
    if not has_agui and run["status"] in TERMINAL:
        chunks = [event["payload"] for event in _events(repository, run_id, 0, "ui.chunk")]
        if chunks:
            text_filter = PublicTextEvents(hide_identifiers=hide_identifiers)
            for index, event in enumerate(legacy_events(run, chunks), start=1):
                for public_event in text_filter.process(event):
                    if index > after:
                        yield f"id: {index}\ndata: {json.dumps(public_event, ensure_ascii=False)}\n\n"
            return
    # Current producers remove private text before reserving/persisting public frames.
    # Only older runs need a prefix scan to reconstruct fragmented-tag filter state.
    cursor = after if run.get("public_identifiers_filtered") else 0
    read_events = live_events or repository.list_events
    text_filter = PublicTextEvents(hide_identifiers=hide_identifiers)
    idle = 0
    while True:
        events = read_events(run_id, after=cursor, limit=1000, event_types=(EVENT_TYPE, MODEL_FRAME_PENDING))
        frames: list[str] = []
        size = 0
        for event in events:
            cursor = max(cursor, event["event_id"])
            if event["type"] == EVENT_TYPE and (payload := _current(event["payload"])) is not None:
                for public_event in text_filter.process(payload):
                    if event["event_id"] > after:
                        frame = f"id: {event['event_id']}\ndata: {json.dumps(public_event, ensure_ascii=False)}\n\n"
                        if batch_bytes <= 0:
                            yield frame
                            continue
                        frame_size = len(frame.encode("utf-8"))
                        if frames and size + frame_size > batch_bytes:
                            yield "".join(frames)
                            frames, size = [], 0
                        frames.append(frame)
                        size += frame_size
                        if size >= batch_bytes:
                            yield "".join(frames)
                            frames, size = [], 0
        if frames:
            # Flush every available page, including a single live token. Never wait
            # for a future frame to fill a transport batch.
            yield "".join(frames)
        if events:
            idle = 0
            continue
        status = repository.get_run(run_id)["status"]
        if status in TERMINAL:
            if not read_events(run_id, after=cursor, limit=1, event_types=(EVENT_TYPE, MODEL_FRAME_PENDING)):
                return
            continue
        idle += 1
        if idle % 200 == 0:
            yield ": heartbeat\n\n"
        await asyncio.sleep(0.05)


def _current(event: dict) -> dict | None:
    """Serve A2UI snapshots of runs recorded before D-69 as OpenUI; drop their transient drafts."""
    if event.get("type") != "ACTIVITY_SNAPSHOT" or event.get("activityType") not in ("a2ui", "a2ui-draft"):
        return event
    return legacy_activity(event)


def _events(repository, run_id: str, after: int, kind: str, limit: int = 100000) -> list[dict]:
    result, cursor = [], after
    while len(result) < limit:
        page = repository.list_events(run_id, after=cursor, limit=min(5000, limit - len(result)),
                                      event_types=(kind,))
        if not page:
            break
        cursor = page[-1]["event_id"]
        result += [event for event in page if event["type"] == kind]
    return result[:limit]
