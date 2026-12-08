"""Concurrent SDK file-store I/O uses one Windows-safe application boundary."""

import asyncio
import json
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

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


def test_ledger_indexes_follow_external_writes_replacements_and_return_copies(tmp_path):
    from app.core import UserError

    store = ApplicationStepStore(tmp_path, None, lambda: None)
    other = FileStepStore(tmp_path)
    effect = ToolEffectRecord(run_id="indexed", tool_name="metadata", tool_call_id="one", status="started")
    store._sync_record_tool_effect(effect)
    result = store._sync_get_tool_effect("indexed", "one")
    assert result.status == "started"
    assert result is not store._sync_get_tool_effect("indexed", "one")
    other._sync_record_tool_effect(replace(effect, status="completed"))
    assert store._sync_get_tool_effect("indexed", "one").status == "completed"
    assert store._sync_list_unresolved_tool_effects("indexed") == []
    path = tmp_path / "indexed/tool_effects.jsonl"
    path.write_text("broken\n", "utf-8")
    with pytest.raises(UserError) as caught:
        store._sync_get_tool_effect("indexed", "one")
    assert caught.value.code == "agent_checkpoint_corrupt"
    path.unlink()
    assert store._sync_get_tool_effect("indexed", "one") is None


def test_event_index_preserves_idempotency_across_stores_and_restart(tmp_path):
    store = ApplicationStepStore(tmp_path, None, lambda: None)
    event = StepEvent(run_id="indexed", step_index=1, kind="tool_call_started",
                      tool_call_id="one", tool_name="metadata", idempotency_key="one")
    store._sync_append_event(event)
    store._sync_append_event(event)
    other = FileStepStore(tmp_path)
    second = replace(event, tool_call_id="two", idempotency_key="two")
    other._sync_append_event(second)
    store._sync_append_event(second)
    fresh = ApplicationStepStore(tmp_path, None, lambda: None)
    fresh._sync_append_event(second)
    records = fresh._sync_list_events("indexed")
    assert [record.tool_call_id for record in records] == ["one", "two"]
    records.clear()
    assert len(fresh._sync_list_events("indexed")) == 2


def test_unchanged_ledger_reads_reuse_indexes_and_owned_appends_invalidate(tmp_path, monkeypatch):
    store = ApplicationStepStore(tmp_path, None, lambda: None)
    effect = ToolEffectRecord(run_id="indexed", tool_name="metadata", tool_call_id="one", status="started")
    store._sync_record_tool_effect(effect)
    assert store._sync_get_tool_effect("indexed", "one").status == "started"

    def forbidden(*_args, **_kwargs):
        raise AssertionError("An unchanged, indexed ledger was parsed again")

    monkeypatch.setattr(store._effects_index("indexed"), "decode", forbidden)
    assert store._sync_get_tool_effect("indexed", "one").status == "started"
    assert len(store._sync_list_unresolved_tool_effects("indexed")) == 1
    event = StepEvent(run_id="indexed", step_index=1, kind="tool_call_started", idempotency_key="one")
    store._sync_append_event(event)
    assert len(store._sync_list_events("indexed")) == 1
    monkeypatch.setattr(store._events_index("indexed"), "decode", forbidden)
    assert len(store._sync_list_events("indexed")) == 1
    store._sync_append_event(event)
    monkeypatch.undo()
    store._sync_record_tool_effect(replace(effect, status="completed"))
    assert not store._effects_index("indexed").loaded
    assert store._sync_get_tool_effect("indexed", "one").status == "completed"
    store._sync_append_event(replace(event, idempotency_key="two"))
    assert not store._events_index("indexed").loaded
    assert len(store._sync_list_events("indexed")) == 2


@pytest.mark.parametrize("ledger", ["effects", "events"])
def test_same_length_external_prefix_edit_during_owned_append_is_not_cached(tmp_path, monkeypatch, ledger):
    store = ApplicationStepStore(tmp_path, None, lambda: None)
    if ledger == "effects":
        first = ToolEffectRecord(run_id="indexed", tool_name="read", tool_call_id="one", status="started")
        write = store._sync_record_tool_effect
        index = store._effects_index("indexed")

        def read(current):
            return [current._sync_get_tool_effect("indexed", call).tool_name for call in ("one", "two")]
    else:
        first = StepEvent(run_id="indexed", step_index=1, kind="tool_call_started", tool_name="read",
                          tool_call_id="one", idempotency_key="one")
        write = store._sync_append_event
        index = store._events_index("indexed")

        def read(current):
            return [event.tool_name for event in current._sync_list_events("indexed")]

    write(first)
    index.load()
    original_open = Path.open
    rewritten = False

    @contextmanager
    def external_edit_after_append(path, *args, **kwargs):
        nonlocal rewritten
        with original_open(path, *args, **kwargs) as stream:
            yield stream
        if path == index.path and args and args[0] == "a" and not rewritten:
            rewritten = True
            raw = path.read_bytes()
            replacement = raw.replace(b'"tool_name": "read"', b'"tool_name": "edit"', 1)
            assert raw != replacement and len(raw) == len(replacement)
            path.write_bytes(replacement)

    monkeypatch.setattr(Path, "open", external_edit_after_append)
    write(replace(first, tool_call_id="two", **({"idempotency_key": "two"} if ledger == "events" else {})))
    assert rewritten
    assert read(store) == read(ApplicationStepStore(tmp_path, None, lambda: None)) == ["edit", "read"]


def test_snapshot_index_matches_sdk_pruning_and_idempotency_after_restart(tmp_path):
    from pydantic_ai_harness.step_persistence import ContinuableSnapshot

    baseline = FileStepStore(tmp_path / "baseline", max_snapshots_per_run=3)
    optimized = ApplicationStepStore(tmp_path / "optimized", None, lambda: None)
    optimized._max_snapshots_per_run = 3
    snapshots = [ContinuableSnapshot(run_id="r", step_index=index, messages=[],
                                     state="complete" if index % 4 == 0 else "interrupted",
                                     idempotency_key=f"key-{index}") for index in range(12)]
    for snapshot in snapshots:
        baseline._sync_save_snapshot(snapshot, [])
        optimized._sync_save_snapshot(snapshot, [])
    for store in (baseline, optimized):
        store._sync_save_snapshot(snapshots[0], [])  # Already pruned, but still in the key ledger.
    left = tmp_path / "baseline/r/snapshots"
    right = tmp_path / "optimized/r/snapshots"
    assert {p.name: p.read_text("utf-8") for p in left.glob("*.json")} == {
        p.name: p.read_text("utf-8") for p in right.glob("*.json")
    }
    fresh = ApplicationStepStore(tmp_path / "optimized", None, lambda: None)
    fresh._max_snapshots_per_run = 3
    fresh._sync_save_snapshot(snapshots[-1], [])
    assert {p.name: p.read_text("utf-8") for p in left.glob("*.json")} == {
        p.name: p.read_text("utf-8") for p in right.glob("*.json")
    }  # The SDK also retains the most recent complete snapshot beyond the limit.


def test_snapshot_index_detects_crash_keys_corrupt_files_and_external_replacement(tmp_path):
    from pydantic_ai_harness.step_persistence import ContinuableSnapshot

    store = ApplicationStepStore(tmp_path, None, lambda: None)
    snapshot = ContinuableSnapshot(run_id="r", step_index=1, messages=[], idempotency_key="first")
    store._sync_save_snapshot(snapshot, [])
    key_path, snap_dir = tmp_path / "r/snapshot-keys.jsonl", tmp_path / "r/snapshots"
    key_path.write_text("", "utf-8")  # Crash after the snapshot, before logging its key.
    store._sync_save_snapshot(snapshot, [])
    assert len(list(snap_dir.glob("*.json"))) == 1
    path = snap_dir / "0.json"
    data = json.loads(path.read_text("utf-8"))
    data["idempotency_key"] = "external-key"
    path.write_text(json.dumps(data), "utf-8")
    assert store._snapshot_key_saved(key_path, snap_dir, "external-key")
    assert not store._snapshot_key_saved(key_path, snap_dir, "first")
    (snap_dir / "1.json").write_text("broken", "utf-8")
    (snap_dir / "2.json").write_text('{"state":"complete"}', "utf-8")
    store._max_snapshots_per_run = 1
    store._sync_prune_snapshots(snap_dir)
    assert path.exists() and (snap_dir / "1.json").exists() and (snap_dir / "2.json").exists()
    assert all(not isinstance(value, dict) for metadata in store._snapshot_metadata_cache.values() for value in metadata)
