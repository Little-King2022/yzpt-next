import asyncio
import json
import threading
import time

import httpx
import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall
from test_agent_runtime import configure, wait_run
from test_modelops import _results, _scripted, create_task, picture
from test_modelops import workshop as workshop

from app.agent import model_retries
from app.agent.agui import sse
from app.agent.language import LANGUAGE_FIRST, VISIBLE_LANGUAGE

SCOPE = {"X-Agent-Scope": "modelops"}
RUNS = "/api/v1/agent/runs"


def start(client, name, prompt="核对资料", **fields):
    response = client.post(RUNS, headers=fields.pop("headers", {}), json={
        "request_id": name, "prompt": prompt, **fields,
    })
    assert response.status_code == 202, response.text
    return response.json()["id"]


def events(client, run_id, headers=None):
    response = client.get(f"{RUNS}/{run_id}/events", headers=headers)
    response.raise_for_status()
    return response.json()


def call(name, identifier, args):
    return {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=identifier)}


@pytest.mark.parametrize("status", [None, 429, 503, 401, 403, 400])
def test_retry_only_transient_model_failures(client, monkeypatch, status):
    monkeypatch.setattr(model_retries, "MAX_BACKOFF_SECONDS", 0)
    configure(client, request_timeout=60)
    seen = {}
    attempts = 0

    async def script(_messages, info):
        nonlocal attempts
        attempts += 1
        assert info.model_settings["timeout"] == 60
        assert "request_timeout" not in info.model_settings
        assert info.model_settings["max_retries"] == 0
        if attempts == 1:
            if status is None:
                raise httpx.ReadTimeout("scripted timeout")
            raise ModelHTTPError(status, "scripted")
        yield "已完成核对"

    _scripted(client, client.app.state.agent_runtime, script, seen)
    run_id = start(client, f"attempt-{status}")
    run = wait_run(client, run_id)
    retried = [event for event in events(client, run_id) if event["type"] == "model.retrying"]
    if status in {401, 403, 400}:
        assert run["status"] == "failed" and attempts == 1 and retried == []
        if status in {401, 403}:
            assert run["error_code"] == "model_credential_rejected"
    else:
        assert run["status"] == "completed" and attempts == 2 and len(retried) == 1
        assert retried[0]["payload"]["reason"] == {None: "timeout", 429: "rate_limit", 503: "server_error"}[status]
    assert VISIBLE_LANGUAGE in seen["instructions"][0]
    text = seen["instructions"][0]
    assert LANGUAGE_FIRST in text and text.index(LANGUAGE_FIRST) < text.index("You are the breeding")


def test_exhausted_model_retries_resume_with_completed_tool_history(client, monkeypatch):
    monkeypatch.setattr(model_retries, "MAX_BACKOFF_SECONDS", 0)
    configure(client)
    seen = {}
    failures = 0
    recovered = False

    async def script(messages, _info):
        nonlocal failures
        returns = _results(messages)
        if not returns:
            yield call("read_workspace_context", "prior-read", {})
        elif recovered:
            assert [part.tool_call_id for part in returns] == ["prior-read"]
            yield "已沿用之前的工作区结果"
        else:
            failures += 1
            yield "这段中断的文字不能进入记录"
            raise httpx.ReadTimeout("scripted stall")

    _scripted(client, client.app.state.agent_runtime, script, seen)
    run_id = start(client, "exhausted")
    run = wait_run(client, run_id)
    assert run["status"] == "failed" and run["error_code"] == "model_timeout"
    assert failures == 1 + model_retries.MAX_RETRIES
    recorded = events(client, run_id)
    assert len([event for event in recorded if event["type"] == "model.retrying"]) == model_retries.MAX_RETRIES
    assert "这段中断的文字" not in str(recorded)

    recovered = True
    response = client.post(f"{RUNS}/{run_id}:continue", json={"request_id": "resume-after-retries"})
    assert response.status_code == 202, response.text
    resumed_id = response.json()["id"]
    resumed = wait_run(client, resumed_id)
    assert resumed["status"] == "completed"
    assert client.get(f"{RUNS}/{run_id}").json()["continuation_run_id"] == resumed_id
    assert "Use the underlying user's language" in seen["instructions"][-1]
    assert not any(item["type"] == "tool.started" for item in events(client, resumed_id))


def test_completed_stream_with_invalid_tool_json_gets_model_feedback(client):
    configure(client)
    seen = {}

    async def script(messages, _info):
        feedback = [part for part in _results(messages) if part.outcome == "retried"]
        if feedback:
            assert feedback[-1].tool_call_id == "bad-call"
            yield "参数已核对"
        else:
            yield {0: DeltaToolCall(name="read_workspace_context", json_args='{"bad":', tool_call_id="bad-call")}

    _scripted(client, client.app.state.agent_runtime, script, seen)
    run_id = start(client, "invalid-completed-tool-call")
    assert wait_run(client, run_id)["status"] == "completed"
    assert len(seen["instructions"]) == 2
    assert not any(item["type"] == "model.retrying" for item in events(client, run_id))


def test_agui_retracts_live_attempt_and_legacy_receives_settled_text(client, monkeypatch):
    configure(client, show_reasoning=True)
    monkeypatch.setattr(model_retries, "MAX_BACKOFF_SECONDS", 0)
    runtime = client.app.state.agent_runtime
    fail_first, finish_retry = threading.Event(), threading.Event()
    attempts = 0

    async def script(messages, info):
        nonlocal attempts
        if not _results(messages):
            yield call("load_capability", "load-compute", {"id": "domain_compute"})
            return
        assert "submit_native_job" in {tool.name for tool in info.function_tools}
        attempts += 1
        if attempts == 1:
            yield {0: DeltaThinkingPart(content="临时思考")}
            yield "临时答复"
            yield {1: DeltaToolCall(name="submit_native_job", json_args=json.dumps({"script": "print('unreachable')"}),
                                    tool_call_id="aborted-valid-call")}
            yield {2: DeltaToolCall(name="read_job", json_args='{"job_id":"broken', tool_call_id="aborted-call")}
            assert await asyncio.to_thread(fail_first.wait, 30)
            raise httpx.ReadTimeout("stream interrupted after tool deltas")
        yield {0: DeltaThinkingPart(content="重试思考")}
        yield "重试答复"
        assert await asyncio.to_thread(finish_retry.wait, 30)
        yield "已完成"

    _scripted(client, runtime, script, {})
    run_id = start(client, "live-retraction")
    agui = sse(runtime.repository, run_id, live_events=runtime.live_model_frames.events)

    async def read_through(stream, predicate):
        async with asyncio.timeout(15):
            result = []
            async for frame in stream:
                for line in frame.splitlines():
                    if line.startswith("data: ") and line != "data: [DONE]":
                        result.append(json.loads(line[6:]))
                        if predicate(result[-1]):
                            return result
        raise AssertionError("Expected live transcript frame was not emitted")

    try:
        first = client.portal.call(read_through, agui, lambda item: item.get("delta") == "临时答复")
        assert any(item.get("delta") == "临时思考" for item in first)
        assert client.get(f"{RUNS}/{run_id}").json()["status"] == "running"
        assert "临时答复" not in str(events(client, run_id))
        assert runtime.jobs.list() == []

        fail_first.set()
        retried = client.portal.call(read_through, agui, lambda item: item.get("delta") == "重试答复")
        retraction = next(item for item in retried if item.get("name") == "yzpt.model_attempt_retracted")
        assert set(retraction["value"]["messageIds"]) == {
            item["messageId"] for item in first if item.get("delta") in {"临时思考", "临时答复"}
        }
        assert any(item.get("activityType") == "yzpt.model_retry" for item in retried)
        assert client.get(f"{RUNS}/{run_id}").json()["status"] == "running"
        assert not any(item["type"] == "ui.chunk" and item["payload"]["type"] == "text-delta"
                       for item in events(client, run_id))
    finally:
        fail_first.set()
        finish_retry.set()
        client.portal.call(agui.aclose)

    assert wait_run(client, run_id)["status"] == "completed"
    assert attempts == 2 and runtime.jobs.list() == []
    durable = events(client, run_id)
    assert all(item["type"] != "model.frame_pending" for item in durable)
    for text in ("临时答复", "临时思考", "aborted-valid-call", "aborted-call"):
        assert text not in str(durable)
        assert text not in str(runtime.repository.load_messages(run_id))
    final_text = [item["payload"]["delta"] for item in durable if item["type"] == "agui"
                  and item["payload"]["type"] == "TEXT_MESSAGE_CONTENT"]
    assert "".join(final_text) == "重试答复已完成"
    runtime.repository.append_event(run_id, "ui.chunk", {
        "type": "data-model-attempt-retracted", "data": {"messageIds": ["old-draft"]}, "transient": True,
    })
    compatibility = client.get(f"{RUNS}/{run_id}/stream")
    assert compatibility.is_success
    chunks = [json.loads(line[6:]) for line in compatibility.text.splitlines()
              if line.startswith("data: ") and line != "data: [DONE]"]
    assert not any(chunk["type"] == "data-model-attempt-retracted" for chunk in chunks)
    assert "".join(chunk["delta"] for chunk in chunks if chunk["type"] == "text-delta") == "重试答复已完成"


def test_workshop_import_retry_wait_and_dataset_overview(workshop, tmp_path):
    configure(workshop)
    task = create_task(workshop)
    source = tmp_path / "中文 数据集"
    for split, groups in (("train", ("甲", "乙")), ("val", ("丙",)), ("test", ("丁",))):
        for group in groups:
            for index in range(3):
                picture(source / split / "images" / group / f"{index}.jpg", value=index * 30)
                label = source / split / "labels" / group / f"{index}.txt"
                label.parent.mkdir(parents=True, exist_ok=True)
                label.write_text("0 0.5 0.5 0.25 0.25\n", "utf-8")
    workshop.app.state.access.grant_source(str(source))
    body = {"task_id": task["id"], "path": str(source)}
    checked = workshop.post("/api/v1/cv/datasets:inspect", json=body)
    assert checked.is_success and checked.json()["compatible"], checked.text
    seen = {}

    async def script(messages, _info):
        returns = _results(messages)
        if not returns:
            yield call("import_cv_dataset", "import-once", {"request": body | {
                "name": "分组样本", "data_format": "yolo", "group_by": "directory",
            }})
        elif len(returns) == 1:
            job = returns[0].content
            assert job.operation_key.endswith(":import-once")
            if "job" not in seen:
                seen["job"] = job.id
                yield "中断前的临时进度"
                yield {0: DeltaToolCall(name="await_jobs", json_args='{"job_ids":["01M8B',
                                        tool_call_id="aborted-wait")}
                raise httpx.ReadTimeout("scripted mid-tool stream failure")
            assert job.id == seen["job"]
            yield call("await_jobs", "wait-once", {"job_ids": [job.id]})
        elif len(returns) == 2:
            completion = seen["completion"] = returns[-1].content
            dataset_id = completion["jobs"][0]["references"]["cv_dataset_id"]
            yield call("read_cv_dataset_overview", "overview-once", {"dataset_id": dataset_id, "limit": 4})
        else:
            seen["overview"] = returns[-1].content
            yield "已核对三个来源划分的四个分组"

    state = workshop.app.state
    _scripted(workshop, state.modelops_runtime, script, seen)
    jobs = state.modelops_jobs
    for _ in range(jobs.cpu_slots):
        assert jobs.slots.acquire(timeout=1)
    try:
        started = time.monotonic()
        run_id = start(workshop, "p5-workshop-e2e", "导入数据集并核对分组", headers=SCOPE, task_id=task["id"])
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            run = workshop.get(f"{RUNS}/{run_id}", headers=SCOPE).json()
            if run["status"] == "waiting_job":
                break
            if run["status"] == "failed":
                pytest.fail(str(run))
            time.sleep(0.05)
        else:
            pytest.fail(f"Agent never entered the wait: {events(workshop, run_id, SCOPE)[-8:]}")
        assert jobs.list()[0]["state"] == "queued"
        assert run_id not in state.modelops_runtime.active
        assert run["watched_jobs"] == [{"id": seen["job"], "title": jobs.list()[0]["title"]}]
        time.sleep(0.2)
        assert len(seen["instructions"]) == 3
        assert "completion" not in seen
    finally:
        for _ in range(jobs.cpu_slots):
            jobs.slots.release()

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        original = workshop.get(f"{RUNS}/{run_id}", headers=SCOPE).json()
        if successor_id := original["continuation_run_id"]:
            run = workshop.get(f"{RUNS}/{successor_id}", headers=SCOPE).json()
            if run["status"] not in {"queued", "running"}:
                break
        time.sleep(0.05)
    assert run["status"] == "completed", run
    assert len(jobs.list()) == 1
    assert seen["completion"]["jobs"][0]["state"] == "succeeded"
    assert seen["completion"]["jobs"][0]["summary"]["image_count"] == 12
    overview = seen["overview"]
    assert overview.total == 12 and overview.group_count == 4
    assert overview.source_split_counts == {"train": 6, "val": 3, "test": 3}
    assert len({item.group for item in overview.samples}) == len(overview.samples) == 4
    assert {item.source_split for item in overview.samples} == {"train", "val", "test"}
    assert all(item.class_counts == {"麦穗": 1} for item in overview.samples)
    assert VISIBLE_LANGUAGE in seen["instructions"][0]
    recorded = events(workshop, run_id, SCOPE) + events(workshop, successor_id, SCOPE)
    transcript = [item["payload"] for item in recorded if item["type"] == "agui"]
    assert [item["toolCallId"] for item in transcript if item["type"] == "TOOL_CALL_START"] == [
        "import-once", "wait-once", "overview-once",
    ]
    assert sum(item["type"] == "model.retrying" for item in recorded) == 1
    assert sum(item.get("activityType") == "yzpt.model_retry" for item in transcript) == 1
    assert not any(item["type"] == "RUN_ERROR" for item in transcript)
    assert "中断前的临时进度" not in str(recorded) and "aborted-wait" not in str(recorded)
    print(f"P5 API: {len(seen['instructions'])} provider attempts, 1 durable Job, 1 retry, "
          f"0 requests while waiting, 1 automatic continuation, 4/12 samples, 3 source splits, "
          f"{time.monotonic() - started:.2f}s")
