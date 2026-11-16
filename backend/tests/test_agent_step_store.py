"""Concurrent SDK file-store I/O uses one Windows-safe application boundary."""

import asyncio
import json
import threading
import time
from dataclasses import replace

import pytest
from pydantic_ai_harness.step_persistence import FileStepStore, StepEvent, ToolEffectRecord

from app.agent.persistence import ApplicationStepStore


def test_parallel_tool_effects_and_event_reads_are_complete_jsonl(tmp_path, monkeypatch):
    active = 0
    peak = 0
    counter = threading.Lock()
    original = FileStepStore._sync_record_tool_effect

    def slow_write(self, record):
        nonlocal active, peak
        with counter:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.002)
            original(self, record)
        finally:
            with counter:
                active -= 1

    monkeypatch.setattr(FileStepStore, "_sync_record_tool_effect", slow_write)
    store = ApplicationStepStore(tmp_path, None, lambda: None)
    count = 64

    async def exercise():
        async def tool(index):
            identifier = str(index)
            effect = ToolEffectRecord(run_id="parallel", tool_name="metadata", tool_call_id=identifier,
                                      status="started")
            await store.record_tool_effect(effect)
            assert (await store.get_tool_effect(run_id="parallel", tool_call_id=identifier)).status == "started"
            await store.append_event(StepEvent(run_id="parallel", step_index=1, kind="tool_call_started",
                                               tool_call_id=identifier, tool_name="metadata"))
            await store.list_events(run_id="parallel")
            await store.record_tool_effect(replace(effect, status="completed"))

        await asyncio.gather(*(tool(index) for index in range(count)))
        assert await store.list_unresolved_tool_effects(run_id="parallel") == []

    asyncio.run(exercise())
    assert peak == 1
    effects = [json.loads(line) for line in (tmp_path / "parallel/tool_effects.jsonl").read_text("utf-8").splitlines()]
    assert len(effects) == count * 2
    assert {item["tool_call_id"] for item in effects} == {str(index) for index in range(count)}
    assert all(sum(item["tool_call_id"] == str(index) for item in effects) == 2 for index in range(count))
    events = [json.loads(line) for line in (tmp_path / "parallel/events.jsonl").read_text("utf-8").splitlines()]
    assert len(events) == count



def test_corrupt_step_ledger_is_reported_without_discarding_it(tmp_path):
    from app.core import UserError

    store = ApplicationStepStore(tmp_path, None, lambda: None)
    directory = tmp_path / "damaged"
    directory.mkdir()
    path = directory / "tool_effects.jsonl"
    path.write_text("ull}\n", encoding="utf-8")

    async def exercise():
        with pytest.raises(UserError) as caught:
            await store.get_tool_effect(run_id="damaged", tool_call_id="one")
        assert caught.value.code == "agent_checkpoint_corrupt"
        with pytest.raises(UserError) as caught:
            await store.list_unresolved_tool_effects(run_id="damaged")
        assert caught.value.code == "agent_checkpoint_corrupt"

    asyncio.run(exercise())
    assert path.read_text("utf-8") == "ull}\n"
