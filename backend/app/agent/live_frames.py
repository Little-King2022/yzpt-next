"""Durable model-frame cursors shared by history reads and live execution."""

from ..db import MODEL_FRAME_PENDING
from .repository import AgentRepository


class LiveModelFrames:
    def __init__(self, repository: AgentRepository) -> None:
        self.repository = repository
        self.pending: dict[int, dict] = {}

    def events(self, run_id: str, after: int = 0, limit: int = 1000,
               *, event_types: tuple[str, ...] | None = None) -> list[dict]:
        resolved = []
        for event in self.repository.list_events(run_id, after, limit, event_types=event_types):
            if event["type"] == MODEL_FRAME_PENDING:
                pending = self.pending.get(event["event_id"])
                if pending is None:
                    # This can be an old DB snapshot, or a cursor reserved just before its
                    # frame was published in memory. Keep the cursor before it and reread.
                    break
                event = pending
            resolved.append(event)
        return resolved
