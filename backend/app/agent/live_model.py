"""Project model text live while keeping unfinished output out of durable history."""

from collections.abc import Callable
from typing import Any

from pydantic_ai.messages import (
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
)
from pydantic_ai.ui.ag_ui import AGUIEventStream

from ..db import MODEL_FRAME_PENDING
from .agui import AG_UI_VERSION, EVENT_TYPE, encode
from .repository import AgentRepository
from .thinking_filter import PublicTextEvents

RETRACTION = "yzpt.model_attempt_retracted"
LEGACY_RETRACTION = "data-model-attempt-retracted"


def is_live_part(event: Any) -> bool:
    if isinstance(event, (PartStartEvent, PartEndEvent)):
        return isinstance(event.part, (TextPart, ThinkingPart))
    return isinstance(event, PartDeltaEvent) and isinstance(event.delta, (TextPartDelta, ThinkingPartDelta))


class LiveModelFrames:
    def __init__(self, repository: AgentRepository) -> None:
        self.repository = repository
        self.pending: dict[int, dict] = {}

    def events(self, run_id: str, after: int = 0, limit: int = 1000) -> list[dict]:
        # Resolve a whole page before yielding any of it. Settlement may happen while a client
        # is receiving the page, but the next read will then see the commit or retraction.
        return [self.pending.get(item["event_id"], item)
                for item in self.repository.list_events(run_id, after, limit)]


class LiveModelAttempt:
    def __init__(self, live: LiveModelFrames, run: dict, make_legacy_stream: Callable[[], Any], *,
                 show_reasoning: bool, hide_identifiers: bool) -> None:
        self.live, self.run_id = live, run["id"]
        self.show_reasoning = show_reasoning
        self.agui = AGUIEventStream(run_input=None, ag_ui_version=AG_UI_VERSION,
                                   thread_id=run["conversation_id"], run_id=self.run_id)
        self.legacy = make_legacy_stream()
        self.agui_text = PublicTextEvents(hide_identifiers=hide_identifiers)
        self.legacy_text = PublicTextEvents(hide_identifiers=hide_identifiers, legacy=True)
        self.frame_ids: list[int] = []
        self.agui_ids: set[str] = set()
        self.legacy_ids: set[str] = set()
        self.legacy_after: list[dict] = []

    def _send(self, kind: str, payload: dict) -> None:
        # Reserve a durable cursor without storing tentative content. Live and committed
        # frames share that cursor, including on reconnect, so committing never repeats text.
        event = self.live.repository.append_event(self.run_id, MODEL_FRAME_PENDING, {})
        identifier = event["event_id"]
        self.live.pending[identifier] = event | {"type": kind, "payload": payload}
        self.frame_ids.append(identifier)

    async def receive(self, event: Any) -> None:
        if not is_live_part(event):
            return
        part = event.delta if isinstance(event, PartDeltaEvent) else event.part
        if isinstance(part, (ThinkingPart, ThinkingPartDelta)):
            if self.show_reasoning:
                async for frame in self.agui.handle_event(event):
                    data = encode(frame)
                    if message_id := data.get("messageId"):
                        self.agui_ids.add(message_id)
                        self._send(EVENT_TYPE, data)
            return
        async for frame in self.agui.handle_event(event):
            for data in self.agui_text.process(encode(frame)):
                self.agui_ids.add(data["messageId"])
                self._send(EVENT_TYPE, data)
        async for frame in self.legacy.handle_event(event):
            data = frame.model_dump(mode="json", by_alias=True, exclude_none=True)
            # Citation chunks are committed with the response, rather than announcing a source
            # from an answer that might be retracted.
            for public in self.legacy_text.process(data):
                if public["type"] in {"text-start", "text-delta", "text-end"}:
                    self.legacy_ids.add(public["id"])
                    self._send("ui.chunk", public)
                else:
                    self.legacy_after.append(public)

    def settle(self, *, accepted: bool) -> None:
        if not self.frame_ids:
            return
        frames = [self.live.pending.pop(identifier) for identifier in self.frame_ids]
        if accepted:
            self.live.repository.settle_model_frames(self.run_id, frames)
            for chunk in self.legacy_after:
                self.live.repository.append_event(self.run_id, "ui.chunk", chunk)
            return
        self.live.repository.settle_model_frames(self.run_id, [])
        for event_type, payload in (
            (EVENT_TYPE, {"type": "CUSTOM", "name": RETRACTION, "value": {"messageIds": sorted(self.agui_ids)}}),
            ("ui.chunk", {"type": LEGACY_RETRACTION, "data": {"messageIds": sorted(self.legacy_ids)},
                          "transient": True}),
        ):
            self.live.repository.append_event(self.run_id, event_type, payload)
