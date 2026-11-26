"""Project model text live while keeping unfinished output out of durable history."""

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


def is_live_part(event: Any) -> bool:
    if isinstance(event, (PartStartEvent, PartEndEvent)):
        return isinstance(event.part, (TextPart, ThinkingPart))
    return isinstance(event, PartDeltaEvent) and isinstance(event.delta, (TextPartDelta, ThinkingPartDelta))


class LiveModelFrames:
    def __init__(self, repository: AgentRepository) -> None:
        self.repository = repository
        self.pending: dict[int, dict] = {}

    def events(self, run_id: str, after: int = 0, limit: int = 1000) -> list[dict]:
        resolved = []
        for event in self.repository.list_events(run_id, after, limit):
            if event["type"] == MODEL_FRAME_PENDING:
                pending = self.pending.get(event["event_id"])
                if pending is None:
                    # This can be an old DB snapshot, or a cursor reserved just before its
                    # frame was published in memory. Keep the cursor before it and reread.
                    break
                event = pending
            resolved.append(event)
        return resolved


class LiveModelAttempt:
    def __init__(self, live: LiveModelFrames, run: dict, *,
                 show_reasoning: bool, hide_identifiers: bool) -> None:
        self.live, self.run_id = live, run["id"]
        self.show_reasoning = show_reasoning
        self.agui = AGUIEventStream(run_input=None, ag_ui_version=AG_UI_VERSION,
                                   thread_id=run["conversation_id"], run_id=self.run_id)
        self.agui_text = PublicTextEvents(hide_identifiers=hide_identifiers)
        self.frame_ids: list[int] = []
        self.agui_ids: set[str] = set()

    def _send(self, payload: dict) -> None:
        # Reserve a durable cursor without storing tentative content. Live and committed
        # frames share that cursor, including on reconnect, so committing never repeats text.
        event = self.live.repository.append_event(self.run_id, MODEL_FRAME_PENDING, {})
        identifier = event["event_id"]
        self.live.pending[identifier] = event | {"type": EVENT_TYPE, "payload": payload}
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
                        self._send(data)
            return
        async for frame in self.agui.handle_event(event):
            for data in self.agui_text.process(encode(frame)):
                self.agui_ids.add(data["messageId"])
                self._send(data)

    def settle(self, *, accepted: bool) -> None:
        if not self.frame_ids:
            return
        frames = [self.live.pending[identifier] for identifier in self.frame_ids] if accepted else []
        self.live.repository.settle_model_frames(self.run_id, frames)
        for identifier in self.frame_ids:
            del self.live.pending[identifier]
        if not accepted:
            self.live.repository.append_event(self.run_id, EVENT_TYPE, {
                "type": "CUSTOM", "name": RETRACTION, "value": {"messageIds": sorted(self.agui_ids)},
            })
