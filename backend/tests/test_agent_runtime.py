"""Controlled model fixtures exercise real tools and protocol, not provider integration."""

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel


def profile_body(model_id="controlled-protocol-fixture", base_url="http://127.0.0.1:11434/v1", **options):
    return {"active_profile_id": "fixture", "profiles": [{
        "id": "fixture", "name": "Fixture", "base_url": base_url,
        "selected_model_id": model_id, "models": [{"model_id": model_id, **options}],
    }]}


def configure(client, **options):
    result = client.put("/api/v1/agent/profiles", json=profile_body(**options))
    assert result.status_code == 200, result.text


# Hosted CI runners are several times slower than a workstation.
TIMEOUT_SCALE = 3 if os.environ.get("CI") else 1


def wait_run(client, run_id, timeout=8, *, follow_jobs=False):
    deadline = time.monotonic() + timeout * TIMEOUT_SCALE
    while time.monotonic() < deadline:
        response = client.get("/api/v1/agent/runs/" + run_id)
        assert response.status_code == 200, response.text
        run = response.json()
        if follow_jobs and run.get("continuation_run_id"):
            run_id = run["continuation_run_id"]
        elif run["status"] not in {"queued", "running"} and not (follow_jobs and run["status"] == "waiting_job"):
            return run
        time.sleep(0.02)
    raise AssertionError("controlled Agent run did not settle")


def test_agent_unconfigured_does_not_disable_classic(client, monkeypatch):
    monkeypatch.setenv("YZPT_AGENT_MODEL", "obsolete-environment-model")
    client.app.state.agent_runtime.settings.write({"agent_model": {"model_id": "obsolete-model"}})
    config = client.get("/api/v1/agent/config").json()
    assert not config["configured"]
    response = client.post("/api/v1/agent/runs", json={"request_id": "missing", "prompt": "读取观测"})
    assert response.status_code == 409
    assert response.json()["code"] == "model_not_configured"
    assert client.get("/api/v1/experiments").status_code == 200


def test_real_workspace_tool_stream_is_persisted_and_replayable(client, observation):
    configure(client)
    identifier = observation["observation"]["id"]
    seen = []

    async def fixture_stream(messages, _info):
        results = [part for msg in messages for part in msg.parts if isinstance(part, ToolReturnPart)]
        if not results:
            yield {0: DeltaToolCall(
                name="read_observation", json_args=json.dumps({"observation_id": identifier}),
                tool_call_id="read-real-observation",
            )}
        else:
            seen.append(results[-1].content)
            yield "已读取"
            yield "测试观测"

    client.app.state.agent_runtime.model_factory = lambda _config: FunctionModel(
        stream_function=fixture_stream,
    )
    response = client.post("/api/v1/agent/runs", json={
        "request_id": "read-observation", "prompt": "读取当前观测元信息",
        "observation_id": identifier,
    })
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed", run
    assert seen and seen[0].id == identifier
    assert seen[0].name == "测试观测"
    stream = client.get(f"/api/v1/agent/runs/{run['id']}/stream")
    assert stream.status_code == 200
    assert stream.headers["x-vercel-ai-ui-message-stream"] == "v1"
    chunks = [json.loads(line[6:]) for line in stream.text.splitlines()
              if line.startswith("data: ") and line != "data: [DONE]"]
    kinds = [chunk["type"] for chunk in chunks]
    assert "tool-input-available" in kinds and "tool-output-available" in kinds
    assert "text-delta" in kinds and kinds[-1] == "finish"
    assert "测试观测" in stream.text
    assert client.get(f"/api/v1/agent/runs/{run['id']}/stream").text == stream.text
    assert len(seen) == 1
    events = client.get(f"/api/v1/agent/runs/{run['id']}/events").json()
    assert any(item["type"] == "tool.finished" for item in events)
    artifacts = Path(__file__).parents[2] / "artifacts"
    artifacts.mkdir(exist_ok=True)
    (artifacts / "agent-protocol-fixture.sse").write_text(stream.text, encoding="utf-8")


def test_deleted_bound_observation_remains_visible_as_missing_to_agent(client, observation):
    configure(client)
    runtime = client.app.state.agent_runtime
    identifier = observation["observation"]["id"]
    contexts = []

    async def fixture_stream(messages, info):
        if "Name this conversation" in (info.instructions or ""):
            yield "观测记录核对"
            return
        results = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if not results:
            runtime.ws.delete("observation", identifier, cascade=True)
            yield {0: DeltaToolCall(name="read_workspace_context", json_args="{}", tool_call_id="refresh")}
        else:
            # The bindings change mid-run, so it arrives appended to the request, not in the cached prefix.
            delivered = [str(part.content) for message in messages for part in message.parts
                         if isinstance(part, UserPromptPart)]
            assert '"missing_binding"' not in info.instructions
            assert any('"missing_binding"' in text and "agent:bindings" in text for text in delivered)
            contexts.append(results[-1].content)
            yield "绑定观测已删除，请选择观测"

    runtime.model_factory = lambda _config: FunctionModel(stream_function=fixture_stream)
    response = client.post("/api/v1/agent/runs", json={
        "request_id": "deleted-bound-observation", "prompt": "核对绑定观测", "observation_id": identifier,
    })
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed" and run["observation_id"] == identifier
    assert contexts[0].hierarchy["missing_binding"] == {"observation_id": identifier}
    assert contexts[0].observation_plot_count is None


def test_exhausted_explicit_tool_retry_returns_a_failed_call(client):
    configure(client)
    runtime = client.app.state.agent_runtime
    seen = []

    async def fixture_stream(messages, info):
        if "Name this conversation" in (info.instructions or ""):
            yield "观测记录核对"
            return
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if returns and returns[-1].outcome == "failed":
            seen.extend(returns)
            yield "缺少有效的观测，请核对"
        else:
            yield {0: DeltaToolCall(name="read_observation", json_args='{"observation_id":"missing"}',
                                    tool_call_id=f"read-missing-{len(returns)}")}

    runtime.model_factory = lambda _config: FunctionModel(stream_function=fixture_stream)
    response = client.post("/api/v1/agent/runs", json={"request_id": "explicit-retry", "prompt": "核对观测"})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed", run
    assert [item.outcome for item in seen] == ["retried", "failed"]
    assert json.loads(seen[-1].content)["code"] == "tool_retry_exhausted"


@pytest.mark.parametrize("keep_repeating", [False, True])
def test_schema_retry_exhaustion_returns_a_bounded_failed_call(client, observation, keep_repeating):
    configure(client)
    runtime = client.app.state.agent_runtime
    observation_id = observation["observation"]["id"]
    seen = []

    async def fixture_stream(messages, info):
        if "Name this conversation" in (info.instructions or ""):
            yield "核对观测"
            return
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if returns and returns[-1].outcome == "success":
            yield "观测已核对"
            return
        args = {"observation_id": observation_id, "extra_field": "raw-value"}
        if returns and returns[-1].outcome == "failed":
            seen.extend(returns)
            if not keep_repeating:
                args.pop("extra_field")
        calls = {0: DeltaToolCall(name="read_observation", json_args=json.dumps(args),
                                  tool_call_id=f"read-observation-{len(returns)}")}
        if not keep_repeating and len(returns) == 1:
            calls[1] = DeltaToolCall(name="read_observation", json_args=json.dumps(args),
                                     tool_call_id="read-observation-parallel")
        yield calls

    runtime.model_factory = lambda _config: FunctionModel(stream_function=fixture_stream)
    response = client.post("/api/v1/agent/runs", json={"request_id": "schema-retry", "prompt": "核对观测"})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert [item.outcome for item in seen] == ["retried", "failed"] + ([] if keep_repeating else ["failed"])
    detail = json.loads(seen[-1].content)
    assert detail["code"] == "tool_arguments_invalid"
    assert detail["issues"] == [{"field": "extra_field", "type": "extra_forbidden"}]
    assert "raw-value" not in seen[-1].content
    if keep_repeating:
        assert run["status"] == "failed" and run["error_code"] == "model_behavior_invalid", run
        assert run["usage"]["tool_calls"] == 0
    else:
        assert run["status"] == "completed", run
        assert run["usage"]["tool_calls"] == 1


def test_file_disappearing_during_tool_read_returns_failure_to_agent(client, monkeypatch):
    from test_agent_harness import start, tool
    from test_agentic_workspace import install_model

    configure(client)
    path = client.app.state.workspace.require() / "临时数据.txt"
    path.write_text("测试", encoding="utf-8")
    original_open = Path.open

    def open_file(self, *args, **kwargs):
        if self == path:
            raise FileNotFoundError("internal file detail")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_file)
    results = []

    async def script(messages, _info):
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if not returns:
            yield tool("load_capability", {"id": "native_files"}, "load-files")
        elif len(returns) == 1:
            yield tool("read_file", {"path": path.name}, "read-file")
        else:
            results.append(returns[-1])
            yield "需要重新确认文件"

    install_model(client, script)
    run = wait_run(client, start(client)["id"])
    assert run["status"] == "completed", run
    assert results[0].outcome == "failed"
    assert json.loads(results[0].content)["code"] == "file_access_failed"
    assert "internal file detail" not in results[0].content


def test_provider_failure_does_not_persist_raw_exception(client):
    configure(client)

    async def failed(_messages, _info):
        raise RuntimeError("sensitive-provider-detail")
        yield "unreachable"

    client.app.state.agent_runtime.model_factory = lambda _config: FunctionModel(stream_function=failed)
    response = client.post("/api/v1/agent/runs", json={"request_id": "failed", "prompt": "读取数据"})
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "failed"
    stream = client.get(f"/api/v1/agent/runs/{run['id']}/stream")
    assert "sensitive-provider-detail" not in stream.text
    assert '"type": "error"' in stream.text


def test_explicit_cancel_settles_while_ui_is_not_subscribed(client):
    configure(client)

    async def slow(_messages, _info):
        yield "开始"
        await asyncio.sleep(10)
        yield "结束"

    client.app.state.agent_runtime.model_factory = lambda _config: FunctionModel(stream_function=slow)
    response = client.post("/api/v1/agent/runs", json={"request_id": "cancel", "prompt": "等待"})
    run_id = response.json()["id"]
    response = client.post(f"/api/v1/agent/runs/{run_id}:cancel", json={"request_id": "stop"})
    assert response.status_code == 200, response.text
    run = wait_run(client, run_id)
    assert run["status"] == "cancelled"
    response = client.post(f"/api/v1/agent/runs/{run_id}:cancel", json={"request_id": "stop"})
    assert response.json()["status"] == "acknowledged"
    assert response.json()["outcome"] == "applied"


def test_model_endpoint_and_metadata_are_bounded(client, observation):
    for endpoint in ("https://user:secret@example.com/v1", "https://example.com/v1?key=secret"):
        response = client.put("/api/v1/agent/profiles", json=profile_body(base_url=endpoint))
        assert response.status_code == 422
    from app.services.observations import observation_summary

    ws = client.app.state.workspace
    ws.add("dataset", {"name": "裁片", "kind": "plot_crop", "meta": {
        "items": [{"pixels": "large payload"}] * 300, "plot_count": 300,
    }}, observation["observation"]["id"])
    summary = observation_summary(ws, observation["observation"]["id"])
    assert summary.datasets[0].metadata == {"plot_count": 300}
