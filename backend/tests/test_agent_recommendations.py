import json
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx2
import pytest
from pydantic_ai.messages import ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.providers import openai as openai_provider
from test_agent_runtime import configure

from app.agent import config as agent_config
from app.agent import recommendations

URL = "/api/v1/agent/recommendations"
MODEL = {"profile_id": "fixture", "model_id": "controlled-protocol-fixture"}


def request(client, *, home=False, **extra):
    headers = {"X-Agent-Scope": "home"} if home else {}
    snapshot = client.get("/api/v1/agent/snapshot", headers=headers).json()
    return {"scene": "home", "model_selection": MODEL, "workspace_id": snapshot["workspace_id"],
            "workspace_epoch": snapshot["workspace_epoch"], **extra}


def candidate(text, fact="project", capability="answer"):
    return {"text": text, "fact_ids": [fact], "capability": capability}


def install(runtime, respond):
    def generate(messages, _):
        content = next(part.content for m in messages for part in m.parts if isinstance(part, UserPromptPart))
        context, _ = json.JSONDecoder().raw_decode(content)
        return ModelResponse(parts=[TextPart(json.dumps({"items": respond(context)}, ensure_ascii=False))])
    runtime.model_factory = lambda _: FunctionModel(generate)


def test_cache_and_validated_correction(client, observation):
    configure(client)
    runtime = client.app.state.agent_runtime
    contexts = []

    def respond(context):
        contexts.append(context)
        return [candidate("核对观测"), candidate("核对观测！"), candidate("不存在", "missing"),
                candidate("虚构工具", capability="invented")] if len(contexts) == 1 else [
                    candidate("检查影像"), candidate("查看测量数量", "measurement_count")]
    install(runtime, respond)
    body = request(client, observation_id=observation["observation"]["id"])
    first = client.post(URL, json=body)
    assert first.status_code == 200, first.text
    items = first.json()["items"]
    assert [item["text"] for item in items] == ["核对观测", "检查影像", "查看测量数量"]
    assert client.post(URL, json=body).json() == first.json()
    assert len(contexts) == 2
    assert not runtime.repository.list_runs()
    facts = contexts[0]["facts"]
    assert facts["project"]["current_observation"]["name"] == "测试观测"
    assert facts["measurement_count"] == 0
    runtime.ws.add("dataset", {"kind": "raster", "name": "新影像"}, observation["observation"]["id"])
    assert client.post(URL, json=body).json()["fingerprint"] != first.json()["fingerprint"]
    assert contexts[-1]["facts"]["dataset_counts"] == {"raster": 1}


def test_home_scope_and_disabled_model(client):
    configure(client)
    runtime = client.app.state.home_runtime
    seen = []
    def respond(context):
        seen.append(context)
        return [candidate("查看最近项目", "home"), candidate("新建项目需要哪些信息", "home"),
                candidate("列出可打开的项目", "recent_projects")]
    install(runtime, respond)
    body = request(client, home=True)
    headers = {"X-Agent-Scope": "home"}
    assert client.post(URL, json=body, headers=headers).status_code == 200
    assert set(seen[0]["facts"]) == {"home", "recent_projects"}
    assert "read_workspace_context" not in seen[0]["capabilities"]
    assert client.post(URL, json=body).status_code == 409
    assert client.post(URL, json=body | {"experiment_id": "foreign"}, headers=headers).status_code == 409
    assert client.post(URL, json=body | {"model_selection": MODEL | {"model_id": "deleted"}}, headers=headers).status_code == 409
    client.post("/api/v1/workspace/close").raise_for_status()
    assert client.post(URL, json=body).status_code == 200


NO_TEMPLATE_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}


@pytest.mark.parametrize(("provider", "model_id", "fields"), [
    ("minimax", "MiniMax-M3", {"thinking": {"type": "disabled"}, "reasoning_split": True}),
    ("minimax", "MiniMax-M3.1-Flash", {"reasoning_effort": "low"}),
    ("deepseek", "deepseek-flash", {"thinking": {"type": "disabled"}}),
    ("custom", "MiniMax-M3", NO_TEMPLATE_THINKING),
    ("rejects-kwargs", "qwen3-agent", {}),
])
def test_home_recommendations_use_provider_specific_lightweight_settings(client, monkeypatch, provider, model_id, fields):
    base_url = "http://127.0.0.1:11434/v1"
    provider_origin = agent_config.origin(base_url)
    if provider == "minimax":
        monkeypatch.setattr(agent_config, "MINIMAX_ORIGINS", {provider_origin})
        monkeypatch.setattr(recommendations, "MINIMAX_ORIGINS", {provider_origin})
    elif provider == "deepseek":
        monkeypatch.setattr(recommendations, "DEEPSEEK_ORIGIN", provider_origin)

    sent = []

    def respond(req):
        payload = json.loads(req.content)
        sent.append(payload)
        if provider == "rejects-kwargs" and "chat_template_kwargs" in payload:
            return httpx2.Response(400, json={"error": {"message": "Unrecognized request argument"}})
        items = [candidate(text, "home") for text in ("查看最近项目", "检查项目设置", "查询项目列表")]
        return httpx2.Response(200, json={
            "id": "recommendation", "object": "chat.completion", "created": 1, "model": model_id,
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps({"items": items}, ensure_ascii=False),
            }}],
        })

    provider_factory = openai_provider.OpenAIProvider

    def mock_provider(**kwargs):
        return provider_factory(**kwargs, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(respond)))

    monkeypatch.setattr(openai_provider, "OpenAIProvider", mock_provider)
    configure(client, base_url=base_url, model_id=model_id)
    body = request(client, home=True, model_selection=MODEL | {"model_id": model_id})
    result = client.post(URL, json=body, headers={"X-Agent-Scope": "home"})
    assert result.status_code == 200, result.text
    assert len(result.json()["items"]) == 3
    if provider == "rejects-kwargs":
        rejected, *_ = sent
        assert rejected["chat_template_kwargs"] == NO_TEMPLATE_THINKING["chat_template_kwargs"]
        sent = sent[1:]
    [payload] = sent
    assert payload["model"] == model_id
    keys = ("thinking", "reasoning_effort", "reasoning_split", "chat_template_kwargs")
    assert {key: payload[key] for key in keys if key in payload} == fields


def test_latest_visible_terminal_and_public_evidence(client):
    configure(client)
    runtime = client.app.state.agent_runtime
    seen = []
    def respond(context):
        seen.append(context)
        key = "failure" if "failure" in context["facts"] else "last_task"
        return [candidate("检查失败原因", key), candidate("复核结果", key),
                candidate("查看作业状态", key)]
    install(runtime, respond)
    binding = runtime.ws.binding()
    def create(key, **extra):
        return runtime.repository.create_run(key, {"request_id": key, "prompt": "核查输入",
            "workspace_id": binding["workspace_id"], "workspace_epoch": binding["workspace_epoch"],
            "conversation_id": "session", **extra}, {})
    first = create("first")
    body = request(client, scene="follow_up", conversation_id="session", run_id=first["id"])
    for status in ["queued", "running", "waiting_job", "waiting_input", "paused", "cancelled", "interrupted", "budget_exhausted"]:
        runtime.repository.update_run(first["id"], status=status)
        assert client.post(URL, json=body).status_code == 409
    runtime.repository.update_run(first["id"], status="failed", error_code="input_missing", message="缺少输入")
    assert client.post(URL, json=body).status_code == 200
    assert seen[-1]["facts"]["last_task"]["message"] == "缺少输入"
    replacement = create("replacement", replaces_run_id=first["id"])
    runtime.repository.update_run(replacement["id"], status="completed", archived_answer="已核查")
    assert client.post(URL, json=body).status_code == 409
    assert client.post(URL, json=body | {"run_id": replacement["id"]}).status_code == 200
    assert seen[-1]["facts"]["last_task"]["answer"] == "已核查"


def test_inflight_domain_change_discards_shared_response(client):
    configure(client)
    runtime = client.app.state.agent_runtime
    entered, release = threading.Event(), threading.Event()
    calls = []
    def respond(context):
        calls.append(context)
        entered.set()
        assert release.wait(5)
        return [candidate("检查布局"), candidate("检查数据"), candidate("检查作业")]
    install(runtime, respond)
    body = request(client)
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(client.post, URL, json=body)
        assert entered.wait(5)
        other = pool.submit(client.post, URL, json=body)
        # A different workspace binding always fails before reaching the pending model.
        assert client.post(URL, json=body | {"workspace_epoch": "obsolete"}).status_code == 409
        runtime.ws.add("experiment", {"name": "新试验"}, body["workspace_id"])
        release.set()
        assert pending.result().status_code == 409
        assert other.result().status_code in (200, 409)  # scheduling can observe the new snapshot
    current = client.post(URL, json=body)
    assert current.status_code == 200 and len(calls) == 2


def test_timeout_and_partial_results_do_not_create_tasks(client):
    import asyncio

    configure(client, request_timeout=1)
    runtime = client.app.state.agent_runtime
    body = request(client)

    async def slow(_messages, _info):
        await asyncio.sleep(5)
        raise AssertionError("Timeout should cancel the request")
    runtime.model_factory = lambda _: FunctionModel(slow)
    response = client.post(URL, json=body)
    assert (response.status_code, response.json()["code"]) == (503, "recommendations_unavailable")

    calls = 0

    async def partial(messages, info):
        nonlocal calls
        calls += 1
        if calls == 2:
            return await slow(messages, info)
        return ModelResponse(parts=[TextPart(json.dumps({"items": [candidate("检查已保存的观测")]}))])

    runtime.model_factory = lambda _: FunctionModel(partial)
    result = client.post(URL, json=body)
    assert result.status_code == 200, result.text
    assert [item["text"] for item in result.json()["items"]] == ["检查已保存的观测"]
    assert client.post(URL, json=body).json() == result.json()
    assert calls == 2
    assert not runtime.repository.list_runs()


def test_modelops_recommendations(client):
    configure(client)
    runtime = client.app.state.modelops_runtime
    headers = {"X-Agent-Scope": "modelops"}
    snapshot = client.get("/api/v1/agent/snapshot", headers=headers).json()
    task = client.post("/api/v1/cv/tasks", json={
        "name": "水稻穗分割", "task_type": "semantic_segmentation", "classes": ["稻穗"],
    }).json()
    seen = []

    def respond(context):
        seen.append(context)
        return [
            candidate("导入带掩膜的水稻穗数据集", "readiness", "import_cv_dataset"),
            candidate("搜索 Hugging Face 语义分割模型", "task", "search_huggingface_models"),
            candidate("检查训练运行时安装状态", "runtime", "install_cv_runtime"),
        ]

    install(runtime, respond)
    body = {
        "scene": "modelops",
        "task_id": task["id"],
        "model_selection": MODEL,
        "workspace_id": snapshot["workspace_id"],
        "workspace_epoch": snapshot["workspace_epoch"],
    }
    first = client.post(URL, json=body, headers=headers)
    assert first.status_code == 200, first.text
    assert len(first.json()["items"]) == 3
    assert seen[0]["facts"]["task"]["name"] == "水稻穗分割"
    assert "import_cv_dataset" in seen[0]["capabilities"]
    assert client.post(URL, json=body).status_code == 409
    refreshed = client.post(URL, json=body | {"refresh_nonce": "manual-1"}, headers=headers)
    assert refreshed.status_code == 200
    assert len(seen) == 2

