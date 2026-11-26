"""Real local HTTP wire tests for OpenAI-compatible provider continuation fields."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from ag_ui.core import Event
from pydantic import TypeAdapter
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from test_agent_harness import start
from test_agent_runtime import configure, profile_body, wait_run
from test_agentic_workspace import agui_events

from app.agent import config as agent_config
from app.agent.persistence import public_history
from app.agent.protocol_context import context_path, load_protocol_context
from app.core import UserError


@pytest.mark.parametrize("finished", [False, True])
def test_openai_stream_terminal_marker_distinguishes_transport_retry_from_tool_feedback(client, finished):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            title = any("Name this conversation" in str(item.get("content")) for item in body["messages"])
            if not title:
                requests.append(body["messages"])
            bad = not title and len(requests) == 1
            if bad:
                chunks = [({"tool_calls": [{"index": 0, "id": "wire-invalid", "type": "function", "function": {
                    "name": "read_workspace_context", "arguments": '{"broken":',
                }}]}, None)]
                if finished:
                    chunks.append(({}, "tool_calls"))
            else:
                chunks = [({"content": "核对"}, None), ({"content": "完成"}, None), ({}, "stop")]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for index, (delta, reason) in enumerate(chunks):
                if not bad and not title and index:
                    time.sleep(0.57)
                data = {"id": "provider-test", "object": "chat.completion.chunk", "created": 1,
                        "model": body["model"], "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                self.wfile.write(("data: " + json.dumps(data) + "\n\n").encode())
                self.wfile.flush()
            if not bad or finished:
                self.wfile.write(b"data: [DONE]\n\n")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        configure(client, base_url=f"http://127.0.0.1:{server.server_port}/v1", request_timeout=1)
        run_id = start(client)["id"]
        run = wait_run(client, run_id, timeout=15)
        assert run["status"] == "completed", run
        assert len(requests) == 2
        assert any(item["role"] == "tool" for item in requests[1]) == finished
        recorded = client.get(f"/api/v1/agent/runs/{run_id}/events").json()
        assert sum(event["type"] == "model.retrying" for event in recorded) == (0 if finished else 1)
        agui, _ = agui_events(client, run_id)
        assert any(event.get("toolCallId") == "wire-invalid" for event in agui) == finished
        assert agui[-1]["type"] == "RUN_FINISHED"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_google_thought_signatures_are_kept_only_in_private_history():
    details = {"thought_signature": "opaque-signature"}
    text = TextPart("visible reply", provider_name="google-cloud", provider_details=details)
    tool = ToolCallPart("read_workspace_context", {}, "read-call", provider_name="google-cloud",
                        provider_details=details | {"other": "retained"})
    protected = [ModelResponse(parts=[text, tool])]

    public = public_history(protected)

    assert public[0].parts[0].content == "visible reply"
    assert public[0].parts[0].provider_details is None
    assert public[0].parts[1].tool_call_id == "read-call"
    assert public[0].parts[1].provider_details == {"other": "retained"}
    assert all(part.provider_details["thought_signature"] == "opaque-signature" for part in protected[0].parts)


@pytest.mark.parametrize(("model_id", "fragmented", "show_reasoning"), [
    ("MiniMax-M3.1-Flash", False, False),
    ("MiniMax-M3.1-Flash", True, False),
    ("MiniMax-M3", False, False),
    ("MiniMax-M3", True, True),
])
def test_generic_provider_echoes_reasoning_and_restores_only_protected_protocol_state(
    client, observation, monkeypatch, model_id, fragmented, show_reasoning,
):
    marker = "synthetic-private-protocol-state"
    requests = []
    observation_id = observation["observation"]["id"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            requests.append(body)
            second_step = any(item["role"] == "tool" for item in body["messages"])
            delta = {"role": "assistant"}
            if body["model"] != "MiniMax-M3" or body.get("reasoning_split") is True:
                delta["reasoning_content"] = marker
            else:
                delta["content"] = f"<think>{marker}</think>"
            if second_step:
                delta["content"] = delta.get("content", "") + "已读取真实观测元信息"
            else:
                delta["tool_calls"] = [{"index": 0, "id": "provider-read", "type": "function",
                                        "function": {"name": "read_observation", "arguments": json.dumps({
                                            "observation_id": observation_id,
                                        })}}]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunks = [(delta, None)]
            if fragmented and not second_step:
                delta["tool_calls"][0]["function"]["arguments"] = "{"
                delta["tool_calls"].append({"index": 1, "id": "provider-context", "type": "function",
                                            "function": {"name": "read_workspace_context", "arguments": "{"}})
                chunks.extend([({"tool_calls": [{"index": 0, "function": {"arguments": piece}}]}, None)
                               for piece in ('"observation_id":', '"' + observation_id[:10],
                                             observation_id[10:] + '"', '}')])
                chunks.append(({"tool_calls": [{"index": 1, "function": {"arguments": "}"}}]}, None))
            chunks.append(({}, "stop" if second_step else "tool_calls"))
            for content, finish in chunks:
                chunk = {"id": "provider-test", "object": "chat.completion.chunk", "created": 1,
                         "model": body["model"], "choices": [{"index": 0, "delta": content,
                         "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    runtime = client.app.state.agent_runtime
    runtime.settings.write({"agent_read_only": True})
    base_url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(agent_config, "MINIMAX_ORIGINS", {agent_config.origin(base_url)})
    configure(client, model_id=model_id, base_url=f"{base_url}/v1", max_requests=8,
              show_reasoning=show_reasoning)
    try:
        first = wait_run(client, start(client, observation_id=observation_id)["id"])
        assert first["status"] == "completed", first
        assert all((item.get("reasoning_split") is True) == (model_id == "MiniMax-M3") for item in requests)
        assistant = next(item for item in requests[1]["messages"] if item.get("tool_calls"))
        assert assistant["reasoning_content"] == marker
        assert marker not in str(assistant.get("content", ""))
        assert not {"delegate_task", "execute_native", "submit_preprocess", "write_file"}.intersection(
            {item["function"]["name"] for item in requests[0]["tools"]}
        )
        record = runtime.repository.get_run(first["id"])
        assert record["provider_context_required"] and record["tool_policy"] == "read_only"
        path = context_path(runtime.ws.require(), first["id"])
        assert path.is_file() and marker.encode() not in path.read_bytes()
        public = runtime.repository.load_messages(first["id"])
        assert marker not in json.dumps(public)
        assert marker not in client.get(f"/api/v1/agent/runs/{first['id']}/stream").text
        events, cursors = agui_events(client, first["id"])
        schema = TypeAdapter(Event)
        for event in events:
            schema.validate_python(event)
        assert events[-1]["type"] == "RUN_FINISHED"
        reasoning = [event for event in events if event["type"] == "REASONING_MESSAGE_CONTENT"]
        assert [event["delta"] for event in reasoning] == ([marker, marker] if show_reasoning else [])
        if show_reasoning:
            replay, _ = agui_events(client, first["id"], after=cursors[events.index(reasoning[0]) - 1])
            assert replay[0] == reasoning[0]
        else:
            assert marker not in json.dumps(runtime.repository.list_events(first["id"]))
        assert marker not in "".join(event["delta"] for event in events if event["type"] == "TEXT_MESSAGE_CONTENT")
        # Public step-store files remain free of private protocol content as well.
        assert all(marker not in item.read_text("utf-8") for item in path.parent.glob("steps/**/*.json"))
        second = wait_run(client, start(client, conversation_id=first["conversation_id"],
                                        observation_id=observation_id)["id"])
        assert second["status"] == "completed", second
        assert runtime.repository.get_run(second["id"])["protocol_context_restored_from"] == first["id"]
        # Conversation naming runs as a separate, asynchronous request; ignore it here.
        task_requests = [item for item in requests if not any(
            "Name this conversation" in str(message.get("content")) for message in item["messages"])]
        restored_tool_turn = next(item for item in task_requests[-1]["messages"] if item.get("tool_calls"))
        assert restored_tool_turn["reasoning_content"] == marker
        moved = path.with_suffix(".missing")
        path.rename(moved)
        try:
            with pytest.raises(UserError) as missing:
                load_protocol_context(runtime.ws.require(), first["id"], public,
                                      record["model_snapshot"], settings=runtime.settings, required=True)
            assert missing.value.code == "protocol_context_unavailable"
        finally:
            moved.rename(path)
        with pytest.raises(UserError) as mismatch:
            load_protocol_context(runtime.ws.require(), first["id"], [*public, {}],
                                  record["model_snapshot"], settings=runtime.settings, required=True)
        assert mismatch.value.code == "protocol_context_unavailable"
        with pytest.raises(UserError) as changed:
            load_protocol_context(runtime.ws.require(), first["id"], public,
                                  record["model_snapshot"] | {"credential_ref": "different"}, settings=runtime.settings,
                                  required=True)
        assert changed.value.code == "protocol_context_model_changed"

        profiles = profile_body(model_id, f"{base_url}/v1")
        profiles["profiles"][0]["enabled"] = True
        profiles["profiles"].append({
            "id": "alternate", "name": "Alternate", "enabled": True, "base_url": f"{base_url}/alternative",
            "models": [{"model_id": "another-model"}],
        })
        assert client.put("/api/v1/agent/profiles", json=profiles).status_code == 200
        third = wait_run(client, start(
            client, conversation_id=first["conversation_id"], observation_id=observation_id,
            model_selection={"profile_id": "alternate", "model_id": "another-model"},
        )["id"])
        assert third["status"] == "completed", third
        assert third["model_selection"] == {"profile_id": "alternate", "model_id": "another-model"}
        switched = [item for item in requests if item.get("model") == "another-model"]
        assert switched
        assert all("reasoning_split" not in item for item in switched)
        assert "已读取真实观测元信息" in str(switched[0]["messages"])
        assert marker not in str(switched[0]["messages"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_readonly_policy_is_inherited_by_successor_after_settings_change(client):
    from pydantic_ai.models.function import FunctionModel
    configure(client)
    runtime = client.app.state.agent_runtime
    runtime.settings.write({"agent_read_only": True})
    run = runtime.repository.create_run("readonly-paused", {"prompt": "暂停只读"},
                                        runtime.config.read().model_dump(mode="json"))
    runtime.repository.update_run(run["id"], status="paused", tool_policy="read_only")
    runtime.settings.write({"agent_read_only": False})
    seen = []

    async def response(_messages, info):
        seen.extend(item.name for item in info.function_tools)
        yield "只读继续"

    runtime.model_factory = lambda _config: FunctionModel(stream_function=response)
    result = client.post(f"/api/v1/agent/runs/{run['id']}:continue", json={"request_id": "continue-readonly"})
    assert result.status_code == 202
    successor = wait_run(client, result.json()["id"])
    assert successor["status"] == "completed"
    assert runtime.repository.get_run(successor["id"])["tool_policy"] == "read_only"
    assert "delegate_task" not in seen and "execute_native" not in seen
