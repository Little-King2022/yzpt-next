import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic_ai.models.function import FunctionModel
from test_agent_runtime import profile_body, wait_run

from app.agent import config
from app.agent.credentials import (
    delete_credential,
    key_path,
    read_credential,
    write_credential,
)
from app.core import UserError
from app.db import Entity


@pytest.fixture
def protected_store(monkeypatch):
    values = {}
    monkeypatch.setattr(config, "read_credential", lambda _settings, ref: values.get(ref))
    monkeypatch.setattr(config, "write_credential", lambda _settings, ref, value: values.__setitem__(ref, value))
    monkeypatch.setattr(config, "delete_credential", lambda _settings, ref: values.pop(ref, None))
    return values


def test_new_credential_does_not_use_native_protection(client, monkeypatch):
    def unexpected(*_args):
        pytest.fail("New keys should not use a platform vault")

    monkeypatch.setattr("app.agent.credentials._dpapi", unexpected)
    monkeypatch.setattr("app.agent.credentials._keychain", unexpected)
    settings = client.app.state.agent_runtime.settings
    reference = "test-profile"
    value = "synthetic-local-test-key"
    write_credential(settings, reference, value)
    assert key_path(settings, reference).read_text("utf-8") == value
    assert read_credential(settings, reference) == value
    delete_credential(settings, reference)
    assert not key_path(settings, reference).exists()


@pytest.mark.parametrize(("base_url", "thinking_field"), [
    ("https://api.deepseek.com", "reasoning_content"),
    ("https://api.deepseek.com/v1", "reasoning_content"),
    ("https://openai-compatible.example/v1", None),
])
def test_deepseek_endpoint_uses_framework_provider_profile(client, protected_store, base_url, thinking_field):
    protected_store["synthetic-ref"] = "synthetic-local-test-key"
    model = client.app.state.agent_runtime.config.model(config.AgentModelConfig(
        model_id="deepseek-flash", base_url=base_url, credential_ref="synthetic-ref",
    ))
    assert model.profile.get("openai_chat_thinking_field") == thinking_field
    assert str(model.client.base_url).rstrip("/") == base_url


def test_presets_prefill_endpoints_without_enabling_models_or_making_requests(client, monkeypatch):
    def unexpected_client(*_args, **_kwargs):
        pytest.fail("Unconfigured presets must not connect to a provider")

    monkeypatch.setattr(config.httpx, "AsyncClient", unexpected_client)
    result = client.get("/api/v1/agent/profiles").json()
    assert result["active_profile_id"] is None
    assert not result["active"]["configured"]
    assert [(item["name"], item["provider"], item["base_url"]) for item in result["profiles"]] == [
        ("OpenAI", "openai", "https://api.openai.com/v1"),
        ("DeepSeek", "openai-compatible", "https://api.deepseek.com"),
        ("MiniMax", "openai-compatible", "https://api.minimax.cn/v1"),
    ]
    for profile in result["profiles"]:
        assert not profile["credential_available"]
        assert profile["models"] == [] and profile["selected_model_id"] is None
        checked = client.get(f"/api/v1/agent/profiles/{profile['id']}/models")
        assert checked.status_code == 409
        assert checked.json()["code"] == "model_credential_missing"


def test_presets_fill_existing_profiles_only_once_and_respect_deletion(client):
    settings = client.app.state.agent_runtime.settings
    stored = profile_body(base_url="https://api.deepseek.com/v1")
    settings.write({config.SETTINGS_KEY: stored})

    result = client.get("/api/v1/agent/profiles").json()
    assert [item["name"] for item in result["profiles"]] == ["Fixture", "OpenAI", "MiniMax"]
    assert result["active_profile_id"] == "fixture"
    assert result["active"]["config"]["model_id"] == "controlled-protocol-fixture"

    updated = client.put("/api/v1/agent/profiles", json=stored)
    assert updated.status_code == 200, updated.text
    assert client.get("/api/v1/agent/profiles").json()["profiles"] == updated.json()["profiles"]
    assert [item["name"] for item in updated.json()["profiles"]] == ["Fixture"]


def test_profiles_isolate_credentials_and_model_options(client, protected_store):
    address = "https://first.example.test/v1"
    body = profile_body("vision-model", address, supports_vision=True, context_window=32768)
    body["profiles"].append({"id": "second", "name": "Second", "base_url": "https://second.example.test/v1",
                             "models": [{"model_id": "text-model"}], "selected_model_id": "text-model"})
    body["api_keys"] = {"fixture": "private-test-key-first", "second": "private-test-key-second"}
    response = client.put("/api/v1/agent/profiles", json=body)
    assert response.status_code == 200, response.text
    view = response.json()
    assert all(item["credential_available"] for item in view["profiles"])
    assert view["active"]["config"]["context_window"] == 32768
    assert view["active"]["config"]["supports_vision"]
    data = client.app.state.agent_runtime.settings.path.read_text("utf-8")
    for value in body.pop("api_keys").values():
        assert value not in response.text and value not in data
    assert len(protected_store) == 2

    body["active_profile_id"] = "second"
    body["profiles"][0]["base_url"] = "https://first.example.test/next"
    updated = client.put("/api/v1/agent/profiles", json=body).json()
    assert updated["profiles"][0]["credential_available"]
    assert updated["active"]["config"]["model_id"] == "text-model"
    assert not updated["active"]["config"]["supports_vision"]
    assert client.get("/api/v1/agent/profiles").json() == updated

    body["profiles"][0]["base_url"] = "https://other.example.test/v1"
    changed = client.put("/api/v1/agent/profiles", json=body).json()
    assert not changed["profiles"][0]["credential_available"]
    assert list(protected_store.values()) == ["private-test-key-second"]
    body["api_keys"] = {"second": None}
    cleared = client.put("/api/v1/agent/profiles", json=body).json()
    assert not cleared["profiles"][1]["credential_available"]
    assert not protected_store


def test_store_failure_preserves_existing_configuration(client, protected_store, monkeypatch):
    body = profile_body()
    body["api_keys"] = {"fixture": "original-test-key"}
    previous = client.put("/api/v1/agent/profiles", json=body).json()

    def fail(*_args):
        raise UserError("无法保存 API 密钥", "credential_unavailable", 409)

    monkeypatch.setattr(config, "write_credential", fail)
    body["api_keys"] = {"fixture": "replacement-test-key"}
    result = client.put("/api/v1/agent/profiles", json=body)
    assert result.status_code == 409 and "replacement-test-key" not in result.text
    assert client.get("/api/v1/agent/profiles").json() == previous
    assert list(protected_store.values()) == ["original-test-key"]


def test_all_enabled_models_are_available_and_disabled_selections_are_rejected(client):
    body = profile_body("shared")
    body["profiles"][0].update(enabled=True, models=[
        {"model_id": "shared"}, {"model_id": "alternate"}, {"model_id": "hidden", "enabled": False},
    ])
    body["profiles"].extend([
        {"id": "secondary", "name": "Secondary", "enabled": True,
         "base_url": "http://127.0.0.1:11435/v1", "models": [{"model_id": "shared"}]},
        {"id": "disabled", "name": "Disabled", "enabled": False,
         "base_url": "http://127.0.0.1:11436/v1", "models": [{"model_id": "shared"}]},
    ])
    result = client.put("/api/v1/agent/profiles", json=body).json()
    assert [(item["profile_id"], item["model_id"]) for item in result["available_models"]] == [
        ("fixture", "shared"), ("fixture", "alternate"), ("secondary", "shared"),
    ]
    assert result["active"]["config"]["profile_id"] == "fixture"
    for profile_id, model_id in [("fixture", "hidden"), ("disabled", "shared")]:
        response = client.post("/api/v1/agent/runs", json={
            "request_id": f"{profile_id}-{model_id}", "prompt": "模型应不可用",
            "model_selection": {"profile_id": profile_id, "model_id": model_id},
        })
        assert response.status_code == 409
        assert response.json()["code"] == "model_selection_unavailable"


def test_session_model_is_saved_and_used_by_later_runs(client):
    body = profile_body("model-a")
    body["profiles"].append({
        "id": "secondary", "name": "Secondary", "enabled": True,
        "base_url": "http://127.0.0.1:11435/v1", "models": [{"model_id": "model-b"}],
    })
    client.put("/api/v1/agent/profiles", json=body).raise_for_status()
    runtime = client.app.state.agent_runtime

    async def stream(_messages, _info):
        yield "完成"

    runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    model_a = {"profile_id": "fixture", "model_id": "model-a"}
    model_b = {"profile_id": "secondary", "model_id": "model-b"}

    def start(request_id, **options):
        response = client.post("/api/v1/agent/runs", json={
            "request_id": request_id, "prompt": "核对对话模型", **options,
        })
        response.raise_for_status()
        run = wait_run(client, response.json()["id"])
        assert run["status"] == "completed"
        return run

    a = start("start-a")
    b = start("start-b", model_selection=model_b)
    assert a["model_selection"] == model_a and b["model_selection"] == model_b
    assert start("follow-b", conversation_id=b["conversation_id"])["model_selection"] == model_b

    # Older sessions only recorded the model on the current run.
    with runtime.ws.session() as session:
        row = session.get(Entity, b["conversation_id"])
        row.data = {k: v for k, v in row.data.items() if k != "model_selection"}
    assert start("legacy-b", conversation_id=b["conversation_id"])["model_selection"] == model_b

    response = client.patch(f"/api/v1/agent/sessions/{a['conversation_id']}", json={
        "model_selection": model_b,
    })
    assert response.json()["model_selection"] == model_b
    assert runtime.repository.get_run(a["id"])["model_selection"] == model_a
    assert start("follow-a", conversation_id=a["conversation_id"])["model_selection"] == model_b

    body["profiles"][1]["enabled"] = False
    client.put("/api/v1/agent/profiles", json=body).raise_for_status()
    assert start("fallback-a", conversation_id=a["conversation_id"])["model_selection"] == model_a
    sessions = client.get("/api/v1/agent/snapshot").json()["sessions"]
    assert next(s for s in sessions if s["id"] == a["conversation_id"])["model_selection"] == model_b


def test_discovery_uses_saved_origin_and_does_not_follow_redirects(client, protected_store):
    test_key = "catalog-test-key"
    requests = []

    class Catalog(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization")))
            if self.path == "/redirect/models":
                self.send_response(302)
                self.send_header("Location", "/v1/models")
                self.end_headers()
                return
            if self.headers.get("Authorization") != f"Bearer {test_key}":
                self.send_response(401)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"id": item} for item in ["beta", "alpha", "beta"]]}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Catalog) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{server.server_port}"
            body = profile_body(base_url=f"{origin}/v1") | {"api_keys": {"fixture": test_key}}
            assert client.put("/api/v1/agent/profiles", json=body).status_code == 200
            route = "/api/v1/agent/profiles/fixture/models"
            assert client.get(route).json() == ["alpha", "beta"]
            body.pop("api_keys")
            body["profiles"][0]["base_url"] = f"{origin}/redirect"
            assert client.put("/api/v1/agent/profiles", json=body).status_code == 200
            assert client.get(route).json()["code"] == "model_discovery_failed"
            assert requests == [("/v1/models", f"Bearer {test_key}"), ("/redirect/models", f"Bearer {test_key}")]
            body["profiles"][0]["base_url"] = f"{origin}/v1"
            body["api_keys"] = {"fixture": "wrong-test-key"}
            assert client.put("/api/v1/agent/profiles", json=body).status_code == 200
            assert client.get(route).json()["code"] == "model_credential_rejected"
        finally:
            server.shutdown()
            thread.join()
