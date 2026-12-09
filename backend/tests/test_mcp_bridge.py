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
from starlette.responses import JSONResponse

from app import mcp_bridge as bridge
from app import mcp_discovery as discovery
from app.agent.ui import BearerProtectedApp


@pytest.mark.parametrize("entry", ["mcp_server.py", "workbuddy_mcp.py"])
def test_cold_stdio_lists_external_schema_without_desktop(tmp_path, entry):
    profile = tmp_path / "冷枚举 中文"

    async def run():
        params = StdioServerParameters(
            command=sys.executable, args=["-I", "-X", "utf8", str(discovery.ROOT / "backend" / entry)],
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
def probe_server(profile, value, monkeypatch, *, service_status=None):
    import secrets

    token = secrets.token_hex(32)
    monkeypatch.setenv("YZPT_MCP_BRIDGE_TOKEN", token)
    monkeypatch.setenv("YZPT_MCP_BRIDGE_DESKTOP_PID", str(os.getpid()))
    server = MCPServer("bridge-test")

    class Probe(BaseModel):
        value: int

    @server.tool()
    def read_probe() -> Probe:
        return Probe(value=value)

    app = server.streamable_http_app(
        streamable_http_path="/api/v1/mcp/local/", json_response=True, stateless_http=True,
    )

    async def probe_app(scope, receive, send):
        if service_status and scope["type"] == "http":
            await JSONResponse({}, status_code=503, headers={"X-YZPT-MCP-Status": service_status})(scope, receive, send)
        else:
            await app(scope, receive, send)

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    runner = uvicorn.Server(uvicorn.Config(BearerProtectedApp(probe_app, token), log_level="error", lifespan="on"))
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
    connector = bridge.MCPBridge(profile)
    connector.tools = {"read_probe": types.Tool(name="read_probe", input_schema={"type": "object"})}
    monkeypatch.setattr(bridge, "start_desktop", lambda *_: pytest.fail("Desktop already running"))
    for value in (1, 2):
        with probe_server(profile, value, monkeypatch):
            actual = asyncio.run(connector.call("read_probe", {}))
            assert actual.structured_content == {"value": value}, actual
        assert not (profile / discovery.DESCRIPTOR).exists()


@pytest.mark.parametrize("status", ["disabled", "unavailable"])
def test_bridge_reports_service_status_without_reconnect(tmp_path, monkeypatch, status):
    profile = tmp_path / "连接 设置"
    connector = bridge.MCPBridge(profile)
    connector.tools = {"read_probe": types.Tool(name="read_probe", input_schema={"type": "object"})}
    with probe_server(profile, 1, monkeypatch, service_status=status):
        result = asyncio.run(asyncio.wait_for(connector.call("read_probe", {}), timeout=5))
    assert result.is_error
    assert json.loads(result.content[0].text)["code"] == f"mcp_server_{status}"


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
    connector = bridge.MCPBridge(tmp_path)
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


def enable_server(client):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    response = client.put("/api/v1/mcp-server", json={"enabled": True, "port": port})
    assert response.is_success and response.json()["running"], response.text
    return port


def test_both_protected_mcp_mounts_keep_separate_lazy_lifecycles(monkeypatch, request):
    calls = []

    def create(*_args, external):
        calls.append(external)
        return MCPServer("external" if external else "desktop")

    monkeypatch.setenv("YZPT_MCP_BRIDGE_TOKEN", "separate-external-token")
    monkeypatch.setattr("app.agent.mcp.create_mcp_server", create)
    client = request.getfixturevalue("client")
    assert not calls

    base = "/api/v1/mcp/"
    professional = base + "local/"
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    basic_headers = {"Host": "127.0.0.1:8000", "Accept": "application/json, text/event-stream"}
    external_headers = basic_headers | {"Authorization": "Bearer separate-external-token"}
    assert client.post(base, json=rpc, headers=external_headers).status_code == 401
    assert client.post(professional, json=rpc, headers=basic_headers).status_code == 401
    disabled = client.post(professional, json=rpc, headers=external_headers)
    assert disabled.status_code == 503 and disabled.headers["X-YZPT-MCP-Status"] == "disabled"
    port = enable_server(client)
    assert not calls

    for _ in range(2):
        response = client.post(professional, json=rpc, headers=external_headers)
        assert response.json()["result"]["tools"] == [], response.text
    assert calls == [True]

    response = client.post(base, json=rpc, headers=basic_headers)
    assert response.json()["result"]["tools"] == [], response.text
    assert calls == [True, False]
    legacy = client.post(base + "workbuddy/", json=rpc, headers=external_headers)
    assert legacy.json()["result"]["tools"] == [], legacy.text
    assert calls == [True, False]
    assert client.put("/api/v1/mcp-server", json={"enabled": False, "port": port}).is_success
    assert client.post(professional, json=rpc, headers=external_headers).status_code == 503


def test_endpoint_metadata_failure_does_not_stop_desktop_backend(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_MCP_BRIDGE_TOKEN", "d" * 64)
    monkeypatch.setenv("YZPT_MCP_BRIDGE_DESKTOP_PID", str(os.getpid()))

    def locked(*_args):
        raise PermissionError("test descriptor is locked")

    monkeypatch.setattr(discovery, "write_local_file", locked)
    with discovery.advertise_endpoint(tmp_path, 12345):
        assert discovery.read_endpoint(tmp_path) is None
