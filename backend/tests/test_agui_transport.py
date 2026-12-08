"""HTTP body batching must preserve SSE frames and never delay a live partial page."""
import asyncio

from app.agent.agui import sse


class Repository:
    def __init__(self, count, status="completed"):
        self.status = status
        self.records = [{"event_id": index + 1, "type": "agui", "payload": {
            "type": "TEXT_MESSAGE_CONTENT", "messageId": "message", "delta": "中文内容" * 4,
        }} for index in range(count)]
        self.reads = 0

    def get_run(self, _run):
        return {"id": "run", "conversation_id": "chat", "status": self.status,
                "public_identifiers_filtered": True, "prompt": "test"}

    def list_events(self, _run, after=0, limit=1000, *, event_types=None):
        self.reads += 1
        return [item for item in self.records if item["event_id"] > after
                and (event_types is None or item["type"] in event_types)][:limit]


def test_transport_batches_preserve_exact_frames_and_reconnect():
    async def collect(size, after=0):
        return [chunk async for chunk in sse(Repository(2501), "run", after, batch_bytes=size)]

    original = asyncio.run(collect(0))
    batched = asyncio.run(collect(65536))
    assert "".join(original) == "".join(batched)
    assert len(batched) < len(original) / 100
    assert all(len(chunk.encode("utf-8")) <= 65536 for chunk in batched)
    assert "".join(asyncio.run(collect(65536, 2400))) == "".join(original[2400:])


def test_single_live_frame_flushes_before_polling_again():
    async def exercise():
        repository = Repository(1, "running")
        stream = sse(repository, "run", batch_bytes=65536)
        try:
            first = await asyncio.wait_for(anext(stream), timeout=0.5)
            assert first.startswith("id: 1\n")
            assert repository.reads == 2  # Existence check plus the available page.
        finally:
            await stream.aclose()

    asyncio.run(exercise())
