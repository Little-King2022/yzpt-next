"""Controlled model fixtures exercise real tools and protocol, not provider integration."""

import asyncio
import json
import os
import time
from pathlib import Path

from pydantic_ai.messages import ToolReturnPart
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


def wait_run(client, run_id, timeout=8):
    deadline = time.monotonic() + timeout * TIMEOUT_SCALE
    while time.monotonic() < deadline:
        response = client.get("/api/v1/agent/runs/" + run_id)
        assert response.status_code == 200, response.text
        run = response.json()
        if run["status"] not in {"queued", "running"}:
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
