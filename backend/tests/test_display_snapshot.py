import asyncio
import json
import sqlite3
import threading
from pathlib import Path

import pytest

from app.agent import display
from app.agent.agui import sse
from app.agent.display import compact_events, display_snapshot, search_documents, search_history
from app.agent.repository import AgentRepository
from app.agent.tasks import TaskBatchRequest, batch_tasks, run_tasks
from app.core import Settings, UserError
from app.db import MODEL_FRAME_PENDING, Workspace


@pytest.fixture
def repository(tmp_path):
    workspace = Workspace(Settings(tmp_path / "settings"))
    workspace.create(tmp_path / "中文 显示缓存", {"name": "显示测试", "region_code": "320682"})
    yield AgentRepository(workspace)
    workspace.engine.dispose()


def create_run(repository, key="run", **fields):
    run = repository.create_run(key, {"prompt": "检查完整原文", **fields}, {})
    repository.update_run(run["id"], status="completed", public_identifiers_filtered=True)
    return repository.get_run(run["id"])


def append(repository, run, payload):
    return repository.append_event(run["id"], "agui", payload)


def fixture_events():
    return json.loads((Path(__file__).parent / "fixtures" / "display_events.json").read_text("utf-8"))["events"]


def test_compaction_is_non_mutating_and_preserves_interleaving():
    events = fixture_events()
    original = json.loads(json.dumps(events))
    compact = compact_events(events)
    fixture = json.loads((Path(__file__).parent / "fixtures" / "display_events.json").read_text("utf-8"))
    assert compact == fixture["compacted"]
    assert events == original
    assert len(compact) < len(events)
    assert compact_events(compact) == compact
    assert [event["delta"] for event in compact if event.get("messageId") == "answer"
            and event["type"] == "TEXT_MESSAGE_CONTENT" and event.get("timestamp") != "invalid"] == [
                "完整原文搜索", "终态后补充", "交错文本",
            ]
    assert [event for event in compact if event["type"] not in {
        "TEXT_MESSAGE_CONTENT", "REASONING_MESSAGE_CONTENT", "TOOL_CALL_ARGS",
    }] == [event for event in events if event["type"] not in {
        "TEXT_MESSAGE_CONTENT", "REASONING_MESSAGE_CONTENT", "TOOL_CALL_ARGS",
    }]


def test_distinct_transport_timestamps_compact_but_invalid_ones_do_not():
    base = {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message", "delta": "x"}
    events = [base | {"timestamp": index} for index in range(500)]
    compact = compact_events(events)
    assert compact == [base | {"timestamp": 0, "delta": "x" * 500}]
    for invalid in ["invalid", None, True]:
        middle = base | {"timestamp": invalid}
        result = compact_events(events[:2] + [middle] + events[2:4])
        assert len(result) == 3 and result[1] == middle


def test_public_snapshot_and_cold_process_cache(repository, monkeypatch):
    run = create_run(repository)
    for event in fixture_events():
        last = append(repository, run, event)
    first = display_snapshot(repository, run["id"])
    assert first.cursor == last["event_id"] and first.complete
    assert first.events == compact_events(fixture_events())
    # A newly opened Workspace has a different epoch but reuses the persisted public cache.
    reopened = Workspace(repository.ws.settings)
    reopened.connect(repository.ws.require())
    monkeypatch.setattr(display, "_public_events", lambda *args, **kwargs: pytest.fail("cache miss"))
    try:
        second = display_snapshot(AgentRepository(reopened), run["id"])
        assert second.events == first.events and second.cursor == first.cursor
        assert second.workspace_epoch != first.workspace_epoch
        assert second.workspace_epoch == reopened.epoch
    finally:
        reopened.engine.dispose()


def test_snapshot_late_patch_and_cache_corruption(repository):
    run = create_run(repository)
    append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "before"})
    first = display_snapshot(repository, run["id"])
    append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "after"})
    second = display_snapshot(repository, run["id"])
    assert second.cursor > first.cursor and second.events[0]["delta"] == "beforeafter"
    path = display._cache_path(repository.ws.require(), run["id"])
    path.write_text('{"partial":', "utf-8")
    assert display_snapshot(repository, run["id"]) == second
    for malformed in ([], None, 7):
        path.write_text(json.dumps(malformed), "utf-8")
        assert display_snapshot(repository, run["id"]) == second


def test_cache_write_and_cleanup_failures_do_not_hide_history(repository, monkeypatch):
    run = create_run(repository)
    append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "可读正文"})

    def locked(*args, **kwargs):
        raise PermissionError("temporary cache file locked")

    monkeypatch.setattr(display.os, "replace", locked)
    monkeypatch.setattr(Path, "unlink", locked)
    snapshot = display_snapshot(repository, run["id"])
    assert snapshot.complete and snapshot.events[0]["delta"] == "可读正文"


def test_search_includes_visible_errors_and_subagent_names(repository):
    run = create_run(repository)
    append(repository, run, {"type": "SUBAGENT_STARTED", "subagentRunId": "child", "name": "独立复核特征词"})
    append(repository, run, {"type": "RUN_ERROR", "message": "已被替换的错误"})
    append(repository, run, {"type": "RUN_ERROR", "message": "终止失败特征词"})
    assert search_history(repository, run["conversation_id"], "已被替换").total == 0
    error = search_history(repository, run["conversation_id"], "终止失败").matches
    assert [(item.kind, item.block_id) for item in error] == [("error", "")]
    child = search_history(repository, run["conversation_id"], "独立复核").matches
    assert [(item.kind, item.block_id) for item in child] == [("subagent", "child")]
    append(repository, run, {"type": "SUBAGENT_STARTED", "subagentRunId": "child", "name": "重复启动第二名称"})
    assert search_history(repository, run["conversation_id"], "独立复核").total == 1
    assert search_history(repository, run["conversation_id"], "第二名称").total == 1
    append(repository, run, {"type": "RUN_STARTED", "threadId": run["conversation_id"], "runId": run["id"]})
    assert search_history(repository, run["conversation_id"], "终止失败").total == 0
    repository.update_run(run["id"], status="interrupted", message="应用退出中断特征词")
    assert search_history(repository, run["conversation_id"], "退出中断").matches[0].kind == "error"


def test_run_metadata_patch_invalidates_cache_without_new_event(repository, monkeypatch):
    run = create_run(repository)
    append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "before"})
    first = display_snapshot(repository, run["id"])
    repository.update_run(run["id"], context={"version": "late patch"})
    original = display._public_events
    rebuilt = []

    def project(*args, **kwargs):
        rebuilt.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(display, "_public_events", project)
    second = display_snapshot(repository, run["id"])
    assert rebuilt and second == first


def test_snapshot_does_not_cross_pending_barrier(repository):
    run = create_run(repository)
    prefix = append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "before"})
    pending = repository.append_event(run["id"], MODEL_FRAME_PENDING, {})
    suffix = append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "after"})
    first = display_snapshot(repository, run["id"])
    assert first.cursor == prefix["event_id"] and not first.complete
    assert first.events[0]["delta"] == "before"
    repository.settle_model_frames(run["id"], [pending | {"type": "agui", "payload": {
        "type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "middle",
    }}])
    second = display_snapshot(repository, run["id"])
    assert second.cursor == suffix["event_id"] and second.complete
    assert second.events[0]["delta"] == "beforemiddleafter"


def test_atomic_prefix_survives_external_append_during_read(repository, monkeypatch):
    run = create_run(repository)
    first = append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "before"})
    original = display._read_cache
    inserted = []

    def append_after_metadata(path, signature):
        if not inserted:
            data = {key: value for key, value in first.items() if key != "event_id"}
            data["payload"] = {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "after"}
            with sqlite3.connect(repository.ws.require() / "yzpt.db") as connection:
                cursor = connection.execute("INSERT INTO run_event(run_id, data) VALUES (?, ?)",
                                            (run["id"], json.dumps(data)))
                inserted.append(cursor.lastrowid)
        return original(path, signature)

    monkeypatch.setattr(display, "_read_cache", append_after_metadata)
    snapshot = display_snapshot(repository, run["id"])
    assert snapshot.cursor == first["event_id"] < inserted[0]
    assert snapshot.events[0]["delta"] == "before"
    assert display_snapshot(repository, run["id"]).events[0]["delta"] == "beforeafter"


def test_read_transaction_does_not_hold_workspace_writer_lock(repository, monkeypatch):
    run = create_run(repository)
    prefix = append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "before"})
    original = display._read_cache
    completed = threading.Event()
    errors = []

    def append_live():
        try:
            append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "after"})
        except Exception as error:
            errors.append(error)
        finally:
            completed.set()

    def during_read(path, signature):
        threading.Thread(target=append_live, daemon=True).start()
        assert completed.wait(2), "display read blocked a live workspace writer"
        assert not errors
        return original(path, signature)

    monkeypatch.setattr(display, "_read_cache", during_read)
    assert display_snapshot(repository, run["id"]).cursor == prefix["event_id"]


@pytest.mark.parametrize("legacy", [False, True])
def test_public_filter_and_same_id_flush_matches_existing_sse(repository, legacy):
    run = create_run(repository)
    repository.update_run(run["id"], public_identifiers_filtered=False)
    if legacy:
        events = [{"type": "text-start", "id": "text"},
                  {"type": "text-delta", "id": "text", "delta": "公开<th"},
                  {"type": "text-delta", "id": "text", "delta": "ink>private</think>内容<"},
                  {"type": "text-end", "id": "text"}, {"type": "finish"}]
        for event in events:
            repository.append_event(run["id"], "ui.chunk", event)
    else:
        events = [{"type": "TEXT_MESSAGE_START", "messageId": "text", "role": "assistant"},
                  {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "公开<th"},
                  {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "ink>private</think>内容<"},
                  {"type": "TEXT_MESSAGE_END", "messageId": "text"},
                  {"type": "RUN_FINISHED", "threadId": run["conversation_id"], "runId": run["id"]}]
        for event in events:
            append(repository, run, event)

    async def collect():
        return [chunk async for chunk in sse(repository, run["id"])]

    seen, expected = set(), []
    for frame in asyncio.run(collect()):
        identifier, data = frame.strip().split("\n", 1)
        if identifier in seen:
            continue
        seen.add(identifier)
        expected.append(json.loads(data.removeprefix("data: ")))
    snapshot = display_snapshot(repository, run["id"])
    assert snapshot.events == compact_events(expected)
    assert "private" not in json.dumps(snapshot.events)


def test_search_projects_current_blocks_and_branch(repository):
    run = create_run(repository, "old")
    for event in fixture_events():
        append(repository, run, event)
    documents = search_documents(fixture_events())
    assert not any("失败的" in text or "草稿" in text or "ignored" in text for _, _, text in documents)
    assert any(kind == "text" and text == "完整原文搜索终态后补充交错文本" for kind, _, text in documents)
    assert search_history(repository, run["conversation_id"], "完整原文").total == 2
    assert search_history(repository, run["conversation_id"], "失败的").total == 0
    matched = search_history(repository, run["conversation_id"], "迟到补丁").matches
    assert [(item.run_id, item.block_id, item.kind) for item in matched] == [(run["id"], "surface", "surface")]
    create_run(repository, "replacement", conversation_id=run["conversation_id"], replaces_run_id=run["id"])
    assert search_history(repository, run["conversation_id"], "迟到补丁").total == 0


def test_search_discards_results_after_workspace_epoch_changes(repository, monkeypatch):
    run = create_run(repository)
    append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "before"})
    original = display.search_documents

    def project(events):
        repository.ws.epoch = "changed-while-matching"
        return original(events)

    monkeypatch.setattr(display, "search_documents", project)
    with pytest.raises(UserError) as caught:
        search_history(repository, run["conversation_id"], "before")
    assert caught.value.code == "workspace_changed"


def test_search_keeps_superseded_input_that_remains_visible(repository):
    run = create_run(repository)
    repository.request_control(run["id"], "supplement", "input", {"prompt": "取消前的可见补充内容"})
    repository.request_control(run["id"], "cancel", "cancel")
    result = search_history(repository, run["conversation_id"], "可见补充")
    assert [(item.kind, item.block_id) for item in result.matches] == [("input", "supplement")]


def test_search_does_not_expose_hidden_continuation_prompt(repository):
    run = create_run(repository, prompt="隐藏的继续生成指令")
    repository.update_run(run["id"], answer_continuation=True)
    append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "可见的继续回复"})
    assert search_history(repository, run["conversation_id"], "生成指令").total == 0
    assert search_history(repository, run["conversation_id"], "继续回复").total == 1


def test_batch_tasks_matches_existing_and_tracks_children_and_approval(repository):
    root = create_run(repository, "parent")
    child = create_run(repository, "child", parent_run_id=root["id"], conversation_id=root["conversation_id"])
    repository.append_event(root["id"], "tool.started", {"toolCallId": "delegate", "toolName": "delegate_agent"})
    repository.append_event(root["id"], "subrun.created", {"child_run_id": child["id"], "prompt": "复核"})
    repository.append_event(child["id"], "tool.started", {"toolCallId": "child-call", "toolName": "read"})
    first = batch_tasks(repository, TaskBatchRequest(run_ids=[root["id"]])).runs[0]
    assert first.tasks == run_tasks(repository, root["id"])
    unchanged = batch_tasks(repository, TaskBatchRequest(run_ids=[root["id"]], versions={root["id"]: first.version})).runs[0]
    assert not unchanged.changed and unchanged.tasks is None
    repository.append_event(child["id"], "tool.finished", {"toolCallId": "child-call", "output": {"ok": True}})
    second = batch_tasks(repository, TaskBatchRequest(run_ids=[root["id"]], versions={root["id"]: first.version})).runs[0]
    assert second.changed and second.tasks == run_tasks(repository, root["id"])
    successor = create_run(repository, "successor", conversation_id=root["conversation_id"])
    repository.update_run(root["id"], pending_approvals=[{"tool_call_id": "delegate"}],
                          continuation_run_id=successor["id"])
    third = batch_tasks(repository, TaskBatchRequest(run_ids=[root["id"]])).runs[0]
    repository.update_run(successor["id"], approval_decisions={"delegate": True})
    fourth = batch_tasks(repository, TaskBatchRequest(run_ids=[root["id"]], versions={root["id"]: third.version})).runs[0]
    assert fourth.changed and fourth.tasks == run_tasks(repository, root["id"])
    assert "delegate" not in [task.id for task in fourth.tasks]


def test_internal_history_cannot_be_read(repository):
    run = create_run(repository, conversation_id="bot-heartbeat-internal")
    with pytest.raises(UserError, match="运行记录不存在"):
        display_snapshot(repository, run["id"])
    with pytest.raises(UserError, match="运行记录不存在"):
        batch_tasks(repository, TaskBatchRequest(run_ids=[run["id"]]))
    with pytest.raises(UserError, match="会话不存在"):
        search_history(repository, "bot-heartbeat-internal", "检查")


def test_display_search_and_task_batch_http_contract(client):
    repository = AgentRepository(client.app.state.workspace)
    run = create_run(repository)
    append(repository, run, {"type": "TEXT_MESSAGE_CONTENT", "messageId": "text", "delta": "可检索原文"})
    repository.append_event(run["id"], "tool.started", {"toolCallId": "call", "toolName": "read"})
    response = client.get(f"/api/v1/agent/runs/{run['id']}/display")
    assert response.status_code == 200, response.text
    assert response.json()["events"][0]["delta"] == "可检索原文"
    result = client.get(f"/api/v1/agent/sessions/{run['conversation_id']}/search", params={"q": "检索"})
    assert result.status_code == 200, result.text
    assert result.json()["matches"][0]["block_id"] == "text"
    batch = client.post("/api/v1/agent/tasks/batch", json={"run_ids": [run["id"]]}).json()
    assert batch["runs"][0]["tasks"][0]["id"] == "call"
    repeat = client.post("/api/v1/agent/tasks/batch", json={
        "run_ids": [run["id"]], "versions": {run["id"]: batch["runs"][0]["version"]},
    }).json()
    assert repeat["runs"][0]["changed"] is False and repeat["runs"][0]["tasks"] is None
