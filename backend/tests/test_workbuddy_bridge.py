import asyncio
import json
import os
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
import uvicorn
from mcp import Client, StdioServerParameters, types
from mcp.server import MCPServer
from pydantic import BaseModel

from app import workbuddy_bridge as bridge
from app import workbuddy_discovery as discovery
from app.agent.ui import BearerProtectedApp


def test_cold_stdio_lists_professional_schema_without_desktop(tmp_path):
    profile = tmp_path / "冷枚举 中文"

    async def run():
        params = StdioServerParameters(
            command=sys.executable, args=["-I", "-X", "utf8", str(discovery.ROOT / "backend/workbuddy_mcp.py")],
            env={"YZPT_USER_DATA": str(profile)},
        )
        async with Client(params, mode="legacy") as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert "read_job" in tools and "resume_cv_training" in tools
            assert "submit_native_job" not in tools and "delete_cv_model" not in tools
            assert tools["submit_cv_training"].input_schema["properties"]["request"].get("$ref")
            unknown = await client.call_tool("submit_native_job", {})
            assert unknown.is_error

    asyncio.run(run())
    assert not profile.exists()


@contextmanager
def probe_server(profile, value, monkeypatch):
    import secrets

    token = secrets.token_hex(32)
    monkeypatch.setenv("YZPT_WORKBUDDY_TOKEN", token)
    monkeypatch.setenv("YZPT_WORKBUDDY_DESKTOP_PID", str(os.getpid()))
    server = MCPServer("bridge-test")

    class Probe(BaseModel):
        value: int

    @server.tool()
    def read_probe() -> Probe:
        return Probe(value=value)

    app = server.streamable_http_app(
        streamable_http_path="/api/v1/mcp/workbuddy/", json_response=True, stateless_http=True,
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    runner = uvicorn.Server(uvicorn.Config(BearerProtectedApp(app, token), log_level="error", lifespan="on"))
    thread = threading.Thread(target=runner.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        with discovery.advertise_endpoint(profile, port):
            if os.name == "nt":
                assert token.encode() not in (profile / discovery.DESCRIPTOR).read_bytes()
            yield
    finally:
        runner.should_exit = True
        thread.join(5)
        listener.close()
        assert not thread.is_alive()


def test_bridge_reconnects_to_rotated_port_and_credential(tmp_path, monkeypatch):
    profile = tmp_path / "连接 测试"
    connector = bridge.WorkBuddyBridge(profile)
    connector.tools = {"read_probe": types.Tool(name="read_probe", input_schema={"type": "object"})}
    monkeypatch.setattr(bridge, "start_desktop", lambda *_: pytest.fail("Desktop already running"))
    for value in (1, 2):
        with probe_server(profile, value, monkeypatch):
            actual = asyncio.run(connector.call("read_probe", {}))
            assert actual.structured_content == {"value": value}, actual
        assert not (profile / discovery.DESCRIPTOR).exists()


def test_concurrent_cold_calls_start_only_one_desktop(tmp_path, monkeypatch):
    started = []
    endpoint = object()

    def active(_profile):
        if started and time.monotonic() - started[0] > 0.05:
            return endpoint, True
        return None, False

    class Process:
        def poll(self):
            return None

    def start(_profile):
        started.append(time.monotonic())
        return Process()

    monkeypatch.setattr(bridge, "active_endpoint", active)
    monkeypatch.setattr(bridge, "start_desktop", start)
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(bridge.ensure_endpoint, [tmp_path] * 3)) == [endpoint] * 3
    assert len(started) == 1


@pytest.mark.parametrize("found", [True, False])
def test_lost_submission_is_looked_up_without_replay(tmp_path, monkeypatch, found):
    connector = bridge.WorkBuddyBridge(tmp_path)
    connector.tools = {"submit_cv_training": types.Tool(name="submit_cv_training", input_schema={})}
    calls = []

    async def send(name, arguments):
        calls.append((name, arguments))
        if name == "submit_cv_training":
            raise ConnectionError("reply lost")
        return types.CallToolResult(content=[], structured_content={"result": {"id": "job-1"} if found else None})

    monkeypatch.setattr(connector, "send", send)
    result = asyncio.run(connector.call("submit_cv_training", {"operation_key": "train-1"}))
    assert calls[-1] == ("read_job_by_operation_key", {"scope": "modelops", "operation_key": "train-1"})
    assert len(calls) == 2
    outcome = json.loads(result.content[0].text)
    assert result.is_error
    if found:
        assert outcome["record_id"] == "job-1" and outcome["code"] == "operation_found_needs_review"
    else:
        assert outcome["code"] == "operation_outcome_unknown"


def test_both_protected_mcp_mounts_keep_separate_lazy_lifecycles(monkeypatch, request):
    calls = []

    def create(*_args, workbuddy):
        calls.append(workbuddy)
        return MCPServer("workbuddy" if workbuddy else "desktop")

    monkeypatch.setenv("YZPT_WORKBUDDY_TOKEN", "separate-workbuddy-token")
    monkeypatch.setattr("app.agent.mcp.create_mcp_server", create)
    client = request.getfixturevalue("client")
    assert not calls

    base = "/api/v1/mcp/"
    professional = base + "workbuddy/"
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    basic_headers = {"Host": "127.0.0.1:8000", "Accept": "application/json, text/event-stream"}
    workbuddy_headers = basic_headers | {"Authorization": "Bearer separate-workbuddy-token"}
    assert client.post(base, json=rpc, headers=workbuddy_headers).status_code == 401
    assert client.post(professional, json=rpc, headers=basic_headers).status_code == 401
    assert not calls

    for _ in range(2):
        response = client.post(professional, json=rpc, headers=workbuddy_headers)
        assert response.json()["result"]["tools"] == [], response.text
    assert calls == [True]

    response = client.post(base, json=rpc, headers=basic_headers)
    assert response.json()["result"]["tools"] == [], response.text
    assert calls == [True, False]


def test_endpoint_metadata_failure_does_not_stop_desktop_backend(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_WORKBUDDY_TOKEN", "d" * 64)
    monkeypatch.setenv("YZPT_WORKBUDDY_DESKTOP_PID", str(os.getpid()))

    def locked(*_args):
        raise PermissionError("test descriptor is locked")

    monkeypatch.setattr(discovery, "write_local_file", locked)
    with discovery.advertise_endpoint(tmp_path, 12345):
        assert discovery.read_endpoint(tmp_path) is None
