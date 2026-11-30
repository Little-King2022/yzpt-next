import time

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import UserPromptPart
from test_agent_model_retries import RUNS, SCOPE, call, start
from test_agent_runtime import configure
from test_modelops import _results, _scripted

from app.api import create_app
from app.core import Settings, now


def running_job(runtime, identifier):
    # Controlled worker record. The service still commits and emits real terminal events.
    runtime.ws.add("job", {
        "id": identifier, "type": "cv", "title": f"作业 {identifier}", "state": "running", "message": "运行中",
        "progress": 0.5, "params": {}, "created_at": now(), **runtime.ws.binding(),
    }, identifier=identifier)


def until(check, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.03)
    raise AssertionError("Agent watch condition never settled")


def read_run(client, run_id, headers=None):
    response = client.get(f"{RUNS}/{run_id}", headers=headers)
    response.raise_for_status()
    return response.json()


def install_script(client, runtime, identifiers, mode="all"):
    seen = {}

    async def script(messages, _info):
        returns = _results(messages)
        if returns and returns[-1].tool_name == "await_jobs":
            content = returns[-1].content
            if "jobs" in content:
                seen["completion"] = content
            else:
                assert content["status"] == "job_watch_ended"
                seen["new_message"] = [part.content for msg in messages for part in msg.parts
                                       if isinstance(part, UserPromptPart)
                                       and not str(part.content).startswith("<system")][-1]
            yield "已处理作业状态"
        else:
            yield call("await_jobs", "await-controlled-jobs", {"job_ids": identifiers, "mode": mode})

    _scripted(client, runtime, script, seen)
    return seen


def wait_durable(client, runtime, run_id, headers=None):
    until(lambda: read_run(client, run_id, headers)["status"] == "waiting_job" and run_id not in runtime.active)
    return read_run(client, run_id, headers)


@pytest.mark.parametrize(("mode", "state"), [("all", "failed"), ("any", "cancelled")])
def test_completion_mode_delivers_terminal_states_and_duplicate_callbacks_are_idempotent(client, mode, state):
    configure(client)
    runtime = client.app.state.agent_runtime
    identifiers = ["controlled-first", "controlled-second"]
    for identifier in identifiers:
        running_job(runtime, identifier)
    seen = install_script(client, runtime, identifiers[::-1], mode)
    run_id = start(client, mode, "完成后核对 " + " ".join(identifiers))
    assert len(wait_durable(client, runtime, run_id)["watched_jobs"]) == 2
    assert len(seen["instructions"]) == 1
    terminal = runtime.jobs.update(identifiers[0], {"state": state, "error_code": state, "message": "真实终态"})
    for _ in range(3):
        runtime.job_watches.notify(terminal)
    if mode == "all":
        time.sleep(0.2)
        assert read_run(client, run_id)["status"] == "waiting_job"
        assert len(seen["instructions"]) == 1
        runtime.jobs.update(identifiers[1], {"state": "succeeded", "message": "已完成", "result": {"report_id": "r1"}})

    successor_id = until(lambda: read_run(client, run_id)["continuation_run_id"])
    until(lambda: read_run(client, successor_id)["status"] == "completed")
    completion = seen["completion"]
    assert completion["jobs"][0]["state"] == state
    assert completion["jobs"][0]["error_code"] == state and completion["jobs"][0]["message"] == "真实终态"
    if mode == "any":
        assert completion["pending_job_ids"] == [identifiers[1]]
        runtime.jobs.update(identifiers[1], {"state": "succeeded", "message": "已完成"})
    else:
        assert completion["pending_job_ids"] == []
        assert completion["jobs"][1]["references"] == {"report_id": "r1"}
    assert len([run for run in runtime.repository.list_runs() if run.get("predecessor_run_id") == run_id]) == 1


@pytest.mark.parametrize("operation", ["pause", "cancel", "input", "message"])
def test_user_controls_remove_watch_before_job_finishes(client, monkeypatch, operation):
    configure(client)
    runtime = client.app.state.agent_runtime
    identifier = "controlled-user-job"
    running_job(runtime, identifier)
    taken = install_script(client, runtime, [identifier])
    run_id = start(client, "watch-control", f"等待 {identifier}")
    waiting = wait_durable(client, runtime, run_id)
    cancelled = []
    monkeypatch.setattr(runtime.jobs, "cancel", lambda job_id: cancelled.append(job_id))
    if operation in {"cancel", "pause"}:
        # The other run's Job is a dependency only. Existing ownership still controls cancellation.
        running_job(runtime, "owned-job")
        runtime.jobs.update("owned-job", {"owner_run_id": run_id})
        result = client.post(f"{RUNS}/{run_id}:{operation}", json={"request_id": "control"})
        assert result.is_success and result.json()["outcome"] == "applied", result.text
        assert cancelled == (["owned-job"] if operation == "cancel" else [])
        assert read_run(client, run_id)["status"] == ("paused" if operation == "pause" else "cancelled")
    elif operation == "message":
        start(client, "new-message", "处理新请求", conversation_id=waiting["conversation_id"])
    else:
        result = client.post(f"{RUNS}/{run_id}/inputs", json={"request_id": "input", "prompt": "处理新请求"})
        assert result.is_success and result.json()["id"] != run_id, result.text
        replay = client.post(f"{RUNS}/{run_id}/inputs", json={"request_id": "input", "prompt": "处理新请求"})
        assert replay.is_success and replay.json()["id"] == result.json()["id"]
    assert read_run(client, run_id)["watched_jobs"] == []
    runtime.jobs.update(identifier, {"state": "succeeded", "message": "已完成"})
    if operation in {"input", "message"}:
        until(lambda: taken.get("new_message") == "处理新请求")
    else:
        assert len(taken["instructions"]) == 1
    assert not read_run(client, run_id)["continuation_run_id"]


@pytest.mark.parametrize("recovery", ["finished", "interrupted", "successor_queued"])
def test_restart_reconciles_waiting_workshop_job_once(tmp_path, monkeypatch, recovery):
    config = tmp_path / "中文 工坊设置"
    monkeypatch.setenv("YZPT_CONFIG", str(config))
    source = tmp_path / "空 示例目录"
    source.mkdir()
    monkeypatch.setenv("YZPT_CV_EXAMPLES", str(source))
    identifier = "restart-job"

    def app():
        return create_app("test-token", "desktop-test", Settings(config))

    auth = {"Authorization": "Bearer test-token"}
    initial = app()
    with TestClient(initial, headers=auth) as client:
        configure(client)
        runtime = initial.state.modelops_runtime
        runtime.ws.ensure()
        running_job(runtime, identifier)
        install_script(client, runtime, [identifier])
        run_id = start(client, "restart", f"等待 {identifier}", headers=SCOPE)
        wait_durable(client, runtime, run_id, SCOPE)
        if recovery == "successor_queued":
            monkeypatch.setattr(runtime.job_watches, "_schedule", lambda _run: None)
        else:
            runtime.job_watches.stop()
        if recovery != "interrupted":
            runtime.jobs.update(identifier, {"state": "succeeded", "message": "已完成"})
        if recovery == "successor_queued":
            queued = until(lambda: read_run(client, run_id, SCOPE)["continuation_run_id"])

    restarted = app()
    runtime = restarted.state.modelops_runtime
    seen = install_script(None, runtime, [identifier])
    with TestClient(restarted, headers=auth) as client:
        successor_id = until(lambda: read_run(client, run_id, SCOPE)["continuation_run_id"])
        until(lambda: read_run(client, successor_id, SCOPE)["status"] == "completed")
        if recovery == "successor_queued":
            assert successor_id == queued
        job = seen["completion"]["jobs"][0]
        if recovery == "interrupted":
            assert job["state"] == "failed" and job["error_code"] == "interrupted"
        else:
            assert job["state"] == "succeeded"
        assert len(seen["instructions"]) == 1
        assert len(runtime.repository.list_runs()) == 2


def test_home_job_can_resume_its_own_conversation(client):
    configure(client)
    runtime = client.app.state.home_runtime
    runtime.ws.ensure()
    identifier = "home-job"
    running_job(runtime, identifier)
    seen = install_script(client, runtime, [identifier])
    headers = {"X-Agent-Scope": "home"}
    run_id = start(client, "home-watch", f"等待 {identifier}", headers=headers)
    original = wait_durable(client, runtime, run_id, headers)
    runtime.jobs.update(identifier, {"state": "succeeded", "message": "已完成"})
    successor = until(lambda: read_run(client, run_id, headers)["continuation_run_id"])
    until(lambda: read_run(client, successor, headers)["status"] == "completed")
    assert read_run(client, successor, headers)["conversation_id"] == original["conversation_id"]
    assert seen["completion"]["jobs"][0]["state"] == "succeeded"


def test_worker_failure_keeps_traceback_evidence_for_the_agent(tmp_path, monkeypatch):
    import queue

    from app import jobs
    from app.agent.job_watches import _compact_job
    from app.cv import jobs as cv_jobs

    def crash(*_args):
        raise RuntimeError("boom at image 2280")

    monkeypatch.setattr(cv_jobs, "run", crash)
    messages: queue.Queue = queue.Queue()
    jobs.worker("cv", str(tmp_path), {}, messages)
    kind, payload = messages.get_nowait()
    assert kind == "error" and payload["error_code"] == "worker_error"
    assert "RuntimeError: boom at image 2280" in payload["error_detail"]
    compact = _compact_job({"id": "j", "title": "检查标注", "state": "failed", "message": payload["message"],
                            "error_code": "worker_error", "error_detail": payload["error_detail"]})
    assert "boom at image 2280" in compact["error_detail"]
