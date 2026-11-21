"""Harness integration uses controlled models and real Windows processes/domain Jobs."""

import asyncio
import json
import threading
import time

import pytest
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from test_agent_runtime import configure, wait_run


def tool(name, arguments, identifier):
    return {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=identifier)}


def start(client, prompt="真实工具测试", **kwargs):
    response = client.post("/api/v1/agent/runs", json={
        "request_id": str(time.time_ns()), "prompt": prompt, **kwargs,
    })
    assert response.status_code == 202, response.text
    return response.json()


def test_skills_plan_native_files_and_recorded_artifacts(client):
    configure(client)
    stage = 0
    tool_names = []

    async def stream(messages, info):
        nonlocal stage
        tool_names.append({item.name for item in info.function_tools})
        calls = [
            ("load_capability", {"id": "observation-inspection"}),
            ("write_plan", {"items": [{"content": "核对真实执行", "status": "in_progress"}]}),
            ("load_capability", {"id": "domain_compute"}),
            ("execute_native", {"script": "print('中文 原生执行')"}),
            ("load_capability", {"id": "native_files"}),
            ("write_file", {"name": "中文 结果.txt", "text": "实际任务文件"}),
        ]
        if stage < len(calls):
            name, args = calls[stage]
            stage += 1
            yield tool(name, args, "stage" + str(stage))
        else:
            yield "已核对原生执行与文件"

    client.app.state.agent_runtime.model_factory = lambda _config: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client)["id"])
    assert run["status"] == "completed", run
    assert "execute_native" not in tool_names[0]
    assert any("execute_native" in names for names in tool_names[3:])
    assert run["plan"]["items"][0]["content"] == "核对真实执行"
    snapshot = client.get("/api/v1/agent/snapshot").json()
    artifacts = [item for item in snapshot["artifacts"] if item["run_id"] == run["id"]]
    assert {item["kind"] for item in artifacts} >= {"stdout", "stderr", "script", "execution_manifest", "task_file"}
    stdout = next(item for item in artifacts if item["kind"] == "stdout")
    preview = client.get(f"/api/v1/agent/artifacts/{stdout['id']}/preview?limit=8").json()
    assert preview["size_bytes"] > 8 and preview["truncated"]
    full = client.get(f"/api/v1/agent/artifacts/{stdout['id']}/preview").json()
    assert "中文 原生执行" in full["text"]


def test_home_file_tool_reports_workspace_mismatch_without_aborting_run(client):
    configure(client)
    project = client.app.state.workspace.require()
    client.post("/api/v1/workspace/close").raise_for_status()
    stage = 0
    results = []

    async def stream(messages, _info):
        nonlocal stage
        stage += 1
        if stage == 1:
            yield tool("load_capability", {"id": "native_files"}, "load-files")
        elif stage == 2:
            yield {
                0: DeltaToolCall(name="list_files", json_args='{"path":"."}', tool_call_id="home-root"),
                1: DeltaToolCall(name="list_files", json_args=json.dumps({"path": str(project)}),
                                 tool_call_id="outside-project"),
            }
        else:
            results.extend(part for msg in messages for part in msg.parts
                           if isinstance(part, ToolReturnPart))
            yield "请打开项目后继续"

    client.app.state.home_runtime.model_factory = lambda _config: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client, prompt="查看最近项目里的数据")["id"])
    assert run["status"] == "completed", run
    denied = next(part for part in results if part.tool_call_id == "outside-project")
    assert denied.tool_name == "list_files" and denied.outcome == "retried"
    assert "先打开该项目" in str(denied.content)
    assert any(part.tool_call_id == "home-root" and part.outcome == "success" for part in results)


def test_active_input_is_consumed_without_creating_or_restarting_run(client):
    configure(client)
    gate = threading.Event()
    started = threading.Event()
    seen = []

    async def stream(messages, _info):
        seen.append(messages)
        if len(seen) == 1:
            yield "正在处理"
            started.set()
            while not gate.is_set():
                await asyncio.sleep(0.02)
            yield "第一段完成"
        else:
            yield "已收到补充"

    client.app.state.agent_runtime.model_factory = lambda _config: FunctionModel(stream_function=stream)
    run = start(client)
    assert started.wait(3)
    response = client.post(f"/api/v1/agent/runs/{run['id']}/inputs", json={
        "request_id": "input-1", "prompt": "补充中文条件",
    })
    assert response.status_code == 202, response.text
    assert response.json()["id"] == run["id"]
    gate.set()
    result = wait_run(client, run["id"])
    assert result["status"] == "completed", result
    assert len(seen) == 2
    text = str([part.content for message in seen[-1] for part in message.parts
                if isinstance(part, UserPromptPart)])
    assert "补充中文条件" in text
    controls = client.get("/api/v1/agent/snapshot").json()["controls"]
    assert next(item for item in controls if item["request_id"] == "input-1")["status"] == "acknowledged"
    assert len(client.get("/api/v1/agent/runs").json()) == 1


def test_parent_cancel_reclaims_finished_child_job_but_preserves_classic(client):
    configure(client)
    child_stage = 0
    factory_count = 0

    async def child_stream(messages, _info):
        nonlocal child_stage
        child_stage += 1
        if child_stage == 1:
            yield tool("load_capability", {"id": "domain_compute"}, "child-load")
        elif child_stage == 2:
            yield tool("submit_native_job", {"script": "import time\ntime.sleep(30)",
                                             "max_runtime_seconds": 60}, "child-job")
        else:
            yield "子任务已提交"

    async def parent_stream(messages, _info):
        returned = any(isinstance(part, ToolReturnPart) and part.tool_name == "delegate_task"
                       for message in messages for part in message.parts)
        if not returned:
            yield tool("delegate_task", {"agent_name": "independent_task", "task": "独立提交辅助任务"},
                       "delegate")
        else:
            yield "等待独立计算"
            await asyncio.sleep(30)
            yield "结束"

    def factory(_config):
        nonlocal factory_count
        factory_count += 1
        return FunctionModel(stream_function=child_stream if factory_count == 1 else parent_stream)

    runtime = client.app.state.agent_runtime
    runtime.model_factory = factory
    run = start(client)
    deadline = time.monotonic() + 6
    child = None
    while time.monotonic() < deadline:
        children = [item for item in runtime.repository.list_runs() if item.get("parent_run_id") == run["id"]]
        if children and children[0]["status"] == "completed":
            child = children[0]
            break
        time.sleep(0.03)
    assert child is not None, runtime.repository.list_runs()
    child_jobs = [job for job in runtime.jobs.list() if job.get("owner_run_id") == child["id"]]
    assert len(child_jobs) == 1
    classic = runtime.jobs.submit("native_exec", "独立 Classic", {
        "run_id": "classic", "script": "import time\ntime.sleep(30)", "timeout_seconds": 60,
    })
    response = client.post(f"/api/v1/agent/runs/{run['id']}:cancel", json={"request_id": "parent-stop"})
    assert response.status_code == 200
    assert wait_run(client, run["id"])["status"] == "cancelled"
    from conftest import wait_job

    assert wait_job(client, child_jobs[0]["id"])["state"] == "cancelled"
    assert next(job for job in runtime.jobs.list() if job["id"] == classic["id"])["state"] in {"queued", "running"}
    runtime.jobs.cancel(classic["id"])


def test_terminal_stream_drains_more_than_one_database_page(client):
    from app.core import now
    from app.db import RunEvent

    runtime = client.app.state.agent_runtime
    run = runtime.repository.create_run("long-stream", {"prompt": "历史流"}, {})
    with runtime.ws.session() as session:
        for number in range(1205):
            session.add(RunEvent(run_id=run["id"], data={
                "schema_version": 1, "at": now(), "workspace_id": run["workspace_id"],
                "run_id": run["id"], "type": "ui.chunk", "payload": {
                    "type": "text-delta", "id": "t", "delta": str(number),
                },
            }))
        session.add(RunEvent(run_id=run["id"], data={
            "schema_version": 1, "at": now(), "workspace_id": run["workspace_id"],
            "run_id": run["id"], "type": "ui.chunk", "payload": {"type": "finish"},
        }))
    runtime.repository.update_run(run["id"], status="completed")
    text = client.get(f"/api/v1/agent/runs/{run['id']}/stream").text
    chunks = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: {")]
    # The public text filter may coalesce adjacent deltas; every page must still be replayed.
    assert "".join(chunk.get("delta", "") for chunk in chunks if chunk["type"] == "text-delta") == "".join(
        str(number) for number in range(1205))
    assert text.endswith('data: {"type": "finish"}\n\ndata: [DONE]\n\n')


def test_mounted_mcp_has_independent_bearer_authentication(client):
    request = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {},
        "clientInfo": {"name": "integration-test", "version": "1"},
    }}
    for token in ("", "Bearer incorrect"):
        response = client.post("/api/v1/mcp/", headers={
            "Authorization": token, "Accept": "application/json, text/event-stream",
        }, json=request)
        assert response.status_code == 401
    response = client.post("/api/v1/mcp/", headers={
        "Accept": "application/json, text/event-stream",
        "Host": "127.0.0.1:8000",
    }, json=request)
    assert response.status_code == 200, response.text
    assert "serverInfo" in response.json()["result"]


def test_budget_exhaustion_keeps_job_supervised_and_explicit_cancel_reclaims_it(client):
    configure(client, model_id="fixture", max_requests=2)

    async def stream(messages, info):
        if "submit_native_job" not in {item.name for item in info.function_tools}:
            yield tool("load_capability", {"id": "domain_compute"}, "budget-load")
        else:
            yield tool("submit_native_job", {"script": "import time\ntime.sleep(30)",
                                             "max_runtime_seconds": 60}, "budget-job")

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _config: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client)["id"])
    assert run["status"] == "budget_exhausted", run
    assert run["usage"]["requests"] == 2
    assert run["usage"]["tool_calls"] >= 2
    error_stream = client.get(f"/api/v1/agent/runs/{run['id']}/stream").text
    assert '"errorText": "本轮执行预算已用尽，可调整预算后继续"' in error_stream
    assert '"errorText": "模型请求失败，请检查模型配置与连接"' not in error_stream
    jobs = [job for job in runtime.jobs.list() if job.get("owner_run_id") == run["id"]]
    assert len(jobs) == 1 and jobs[0]["state"] in {"running", "queued"}
    assert jobs[0]["execution_policy"]["max_runtime_seconds"] == 60
    assert runtime.repository.load_messages(run["id"])
    response = client.post(f"/api/v1/agent/runs/{run['id']}:cancel", json={"request_id": "cancel-budget"})
    assert response.json()["outcome"] == "applied"
    from conftest import wait_job

    assert wait_job(client, jobs[0]["id"])["state"] == "cancelled"


def test_model_snapshot_and_session_title_survive_configuration_change(client, monkeypatch):
    configure(client)
    runtime = client.app.state.agent_runtime
    scheduled = []
    real_schedule = runtime._schedule
    monkeypatch.setattr(runtime, "_schedule", lambda run, binding: scheduled.append((run, binding)))
    run = start(client)
    configure(client, model_id="different-model")
    seen = []

    async def stream(_messages, _info):
        yield "完成"

    def model(config):
        seen.append(config.model_id)
        return FunctionModel(stream_function=stream)

    runtime.model_factory = model
    monkeypatch.setattr(runtime, "_schedule", real_schedule)
    client.portal.call(lambda: real_schedule(*scheduled[0]))
    assert wait_run(client, run["id"])["status"] == "completed"
    assert seen and set(seen) == {"controlled-protocol-fixture"}
    response = client.put(f"/api/v1/agent/sessions/{run['conversation_id']}", json={"title": "保留的会话名"})
    assert response.status_code == 200
    second = wait_run(client, start(client, conversation_id=run["conversation_id"])["id"])
    assert second["status"] == "completed"
    session = client.get("/api/v1/agent/sessions").json()[0]
    assert session["title"] == "保留的会话名" and session["current_run_id"] == second["id"]


def test_application_shutdown_marks_active_model_interrupted(client):
    configure(client)
    started = threading.Event()

    async def slow(_messages, _info):
        yield "处理中"
        started.set()
        await asyncio.sleep(30)
        yield "完成"

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _config: FunctionModel(stream_function=slow)
    run = start(client)
    assert started.wait(3)
    client.portal.call(runtime.shutdown)
    result = client.get(f"/api/v1/agent/runs/{run['id']}").json()
    assert result["status"] == "interrupted", result
    assert result["error_code"] == "application_shutdown"
    assert result["message"] == "运行因应用退出而中断"
    assert runtime.repository.load_messages(run["id"])
    assert not runtime.active


@pytest.mark.parametrize(("action", "expected"), [("pause", "paused"), ("cancel", "cancelled")])
def test_shutdown_preserves_pending_explicit_control(client, action, expected):
    configure(client)
    started = threading.Event()

    async def slow(_messages, _info):
        yield "处理中"
        started.set()
        await asyncio.sleep(30)
        yield "完成"

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _config: FunctionModel(stream_function=slow)
    run = start(client)
    assert started.wait(3)

    async def control_then_shutdown():
        runtime.control(run["id"], "explicit-" + action, action)
        await runtime.shutdown()

    client.portal.call(control_then_shutdown)
    result = runtime.repository.get_run(run["id"])
    assert result["status"] == expected
    control = next(item for item in client.get("/api/v1/agent/snapshot").json()["controls"]
                   if item["request_id"] == "explicit-" + action)
    assert control["status"] == "acknowledged" and control["outcome"] == "applied"


def test_continue_budget_is_persisted_idempotently_without_changing_model(client, monkeypatch):
    configure(client)
    runtime = client.app.state.agent_runtime
    monkeypatch.setattr(runtime, "_schedule", lambda *_: None)
    run = start(client)
    runtime.repository.update_run(run["id"], status="budget_exhausted")
    budget = {"max_requests": 18, "max_tool_calls": 40, "max_tokens": 300000, "max_runtime_seconds": 300}
    url = f"/api/v1/agent/runs/{run['id']}:continue"
    response = client.post(url, json={"request_id": "more-budget", "budget": budget})
    assert response.status_code == 202, response.text
    successor = response.json()
    assert client.post(url, json={"request_id": "more-budget", "budget": budget}).json()["id"] == successor["id"]
    snapshot = runtime.repository.get_run(successor["id"])["model_snapshot"]
    assert all(snapshot[key] == value for key, value in budget.items())
    assert snapshot["model_id"] == runtime.repository.get_run(run["id"])["model_snapshot"]["model_id"]
    assert client.post(url, json={"request_id": "more-budget", "budget": budget | {"max_tokens": 400000}}).status_code == 409


def test_missing_file_returns_retry_and_model_can_recover(client):
    configure(client)
    retry_seen = []
    async def stream(messages, info):
        if "read_file" not in {item.name for item in info.function_tools}:
            yield tool("load_capability", {"id": "native_files"}, "load")
        elif any(isinstance(part, ToolReturnPart) and part.tool_name == "read_file"
                 and "文件不存在" in str(part.content) for message in messages for part in message.parts):
            retry_seen.append(True)
            yield "文件不存在，已记录缺失"
        else:
            yield tool("read_file", {"path": "results/不存在.txt"}, "missing")
    client.app.state.agent_runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client)["id"])
    assert run["status"] == "completed" and retry_seen, json.dumps(run, ensure_ascii=False)
