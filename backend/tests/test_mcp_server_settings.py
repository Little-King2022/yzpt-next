import socket

import httpx
from fastapi.testclient import TestClient

from app.api import create_app
from app.core import Settings
from app.mcp_server_settings import DEFAULT_PORT, SETTINGS_KEY

CONTROL_PATH = "/api/v1/mcp-server"
DESKTOP_AUTH = {"Authorization": "Bearer desktop-token"}
BRIDGE_AUTH = {"Authorization": "Bearer bridge-token"}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def desktop(settings: Settings) -> TestClient:
    return TestClient(
        create_app("desktop-token", "desktop-key", settings),
        base_url="http://127.0.0.1:8765",
        headers=DESKTOP_AUTH,
    )


def configure(client: TestClient, *, enabled: bool, port: int) -> dict:
    response = client.put(CONTROL_PATH, json={"enabled": enabled, "port": port})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def tcp_open(port: int) -> bool:
    with socket.socket() as test:
        test.settimeout(0.5)
        return test.connect_ex(("127.0.0.1", port)) == 0


def test_mcp_listener_is_local_authenticated_and_independent(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_MCP_BRIDGE_TOKEN", "bridge-token")
    settings = Settings(tmp_path / "settings")
    port = free_port()
    with desktop(settings) as client, httpx.Client(trust_env=False, timeout=15) as http:
        assert client.get(CONTROL_PATH, headers={"Authorization": ""}).status_code == 401
        assert client.put(CONTROL_PATH, headers=BRIDGE_AUTH, json={"enabled": True, "port": port}).status_code == 401
        response = client.get(CONTROL_PATH)
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json() == {
            "enabled": False, "running": False, "port": DEFAULT_PORT,
            "url": None, "access_token": None, "error": None,
        }
        assert client.put(CONTROL_PATH, json={"enabled": True, "port": 22}).status_code == 422
        disabled = client.post("/api/v1/mcp/local/", headers=BRIDGE_AUTH, json=LIST_TOOLS)
        assert disabled.status_code == 503
        assert disabled.headers["X-YZPT-MCP-Status"] == "disabled"

        status = configure(client, enabled=True, port=port)
        assert status["enabled"] and status["running"] and status["error"] is None
        assert status["url"] == f"http://127.0.0.1:{port}/mcp"
        token = status["access_token"]
        assert token and token not in settings.path.read_text("utf-8")
        assert client.get("/api/v1/settings").text.find(token) == -1
        url = status["url"]
        assert http.post(url, headers=MCP_HEADERS, json=LIST_TOOLS).status_code == 401
        assert http.post(url, headers=MCP_HEADERS | DESKTOP_AUTH, json=LIST_TOOLS).status_code == 401
        assert http.post(url, headers=MCP_HEADERS | BRIDGE_AUTH, json=LIST_TOOLS).status_code == 401
        headers = MCP_HEADERS | {"Authorization": f"Bearer {token}"}
        assert http.post(url, headers=headers | {"Origin": "https://example.com"}, json=LIST_TOOLS).status_code == 403
        assert http.post(url, headers=headers | {"Host": f"example.com:{port}"}, json=LIST_TOOLS).status_code == 403
        assert http.get(f"http://127.0.0.1:{port}/health", headers=headers).status_code == 404
        listing = http.post(url, headers=headers, json=LIST_TOOLS)
        assert listing.status_code == 200, listing.text
        names = {tool["name"] for tool in listing.json()["result"]["tools"]}
        assert {"read_workspace_binding", "read_workspace_context", "read_job_by_operation_key"} <= names
        assert "submit_native_job" not in names
        standard = client.post("/api/v1/mcp/", headers=MCP_HEADERS, json=LIST_TOOLS)
        assert standard.status_code == 200, standard.text
        assert "submit_native_job" in {tool["name"] for tool in standard.json()["result"]["tools"]}
        for path in ("/api/v1/mcp/local/", "/api/v1/mcp/workbuddy/"):
            bridge = client.post(path, headers=MCP_HEADERS | BRIDGE_AUTH, json=LIST_TOOLS)
            assert bridge.status_code == 200, bridge.text
            assert {tool["name"] for tool in bridge.json()["result"]["tools"]} == names

        disabled = configure(client, enabled=False, port=port)
        assert not disabled["running"] and disabled["access_token"] is None
        assert not tcp_open(port)
        assert client.post("/api/v1/mcp/", headers=MCP_HEADERS, json=LIST_TOOLS).status_code == 200
        enabled_again = configure(client, enabled=True, port=port)
        assert enabled_again["running"] and enabled_again["access_token"] == token
    assert not tcp_open(port)

    with desktop(settings) as client:
        status = client.get(CONTROL_PATH).json()
        assert status["running"] and status["port"] == port and status["access_token"] == token
    assert not tcp_open(port)


def test_mcp_listener_remembers_busy_port_and_retries(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_MCP_BRIDGE_TOKEN", "bridge-token")
    settings = Settings(tmp_path / "settings")
    with desktop(settings) as client:
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            port = occupied.getsockname()[1]
            status = configure(client, enabled=True, port=port)
            assert status["enabled"] and not status["running"] and str(port) in status["error"]
            assert status["access_token"] is None and status["url"] is None
            assert settings.read()[SETTINGS_KEY] == {"enabled": True, "port": port}
            unavailable = client.post("/api/v1/mcp/local/", headers=BRIDGE_AUTH, json=LIST_TOOLS)
            assert unavailable.status_code == 503
            assert unavailable.headers["X-YZPT-MCP-Status"] == "unavailable"

        status = configure(client, enabled=True, port=port)
        assert status["running"] and status["error"] is None
        replacement = free_port()
        changed = configure(client, enabled=True, port=replacement)
        assert changed["running"] and changed["access_token"] == status["access_token"]
        assert not tcp_open(port) and tcp_open(replacement)


def test_direct_requests_observe_the_managed_backend_repair_fence(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_MANAGED_BACKEND", "1")
    monkeypatch.setenv("YZPT_REPAIR_VERIFY", "repair-1")
    port = free_port()
    settings = Settings(tmp_path / "settings")
    settings.write({SETTINGS_KEY: {"enabled": True, "port": port}})
    with desktop(settings) as client, httpx.Client(trust_env=False, timeout=15) as http:
        status = client.get(CONTROL_PATH).json()
        url = status["url"]
        headers = MCP_HEADERS | {"Authorization": f"Bearer {status['access_token']}"}
        assert http.post(url, headers=MCP_HEADERS, json=LIST_TOOLS).status_code == 401
        fenced = http.post(url, headers=headers, json=LIST_TOOLS)
        assert fenced.status_code == 409 and fenced.json()["code"] == "repair_draining"
        assert client.post(
            "/internal/backend-maintenance/repair-1/release",
            headers={"X-Desktop-Key": "desktop-key"},
        ).status_code == 200
        listing = http.post(url, headers=headers, json=LIST_TOOLS)
        assert listing.status_code == 200, listing.text
