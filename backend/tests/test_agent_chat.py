"""Agentic chat behavior across the Harness, HTTP API and durable workspace."""

import asyncio
import json
import time
from zipfile import ZipFile

import httpx
import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.messages import UserPromptPart
from pydantic_ai.models.function import DeltaToolCall
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import agui_events, install_model, tool_results

from app.agent import tts, web
from app.agent.attachment_readers import read_powerpoint

RUNS = "/api/v1/agent/runs"
HISTORY = "/api/v1/agent/history"


def test_replay_continuation_and_archive_round_trip(client):
    configure(client)
    seen = {}

    async def script(_messages, _info):
        yield "公开回答"

    install_model(client, script, seen=seen)

    def run(request, prompt, **body):
        response = client.post(RUNS, json={"request_id": request, "prompt": prompt, **body})
        assert response.status_code == 202, response.text
        result = wait_run(client, response.json()["id"])
        assert result["status"] == "completed", result
        return result

    first = run("initial", "最初问题")
    session = first["conversation_id"]
    middle = run("original", "原消息待修改", conversation_id=session)
    latest = run("descendant", "后续旧问题", conversation_id=session)
    replaced = run("edited", "改后的问题", conversation_id=session, replaces_run_id=middle["id"])
    assert "最初问题" in " ".join(seen["prompts"][-1])
    assert "改后的问题" in " ".join(seen["prompts"][-1])
    assert not any("原消息待修改" in item or "后续旧问题" in item for item in seen["prompts"][-1])
    assert client.get(f"{RUNS}/{latest['id']}").status_code == 200
    response = client.post(RUNS, json={
        "request_id": "stale", "prompt": "不能替换隐藏分支",
        "conversation_id": session, "replaces_run_id": middle["id"],
    })
    assert response.status_code == 409

    continuation_url = f"{RUNS}/{replaced['id']}:continue"
    continuation = {"request_id": "answer-continuation", "answer": True}
    response = client.post(continuation_url, json=continuation)
    assert response.status_code == 202, response.text
    successor = wait_run(client, response.json()["id"])
    assert successor["answer_continuation"] and successor["status"] == "completed"
    assert client.post(continuation_url, json=continuation).json()["id"] == successor["id"]
    assert any("接着上一段公开回答" in item for item in seen["prompts"][-1])

    assert client.patch(f"/api/v1/agent/sessions/{session}", json={"title": "归档演练"}).status_code == 200
    archive = client.get(f"/api/v1/agent/sessions/{session}/history")
    assert archive.status_code == 200, archive.text
    body = archive.json()
    assert body["conversations"][0]["title"] == "归档演练"
    turns = body["conversations"][0]["turns"]
    assert [turn["prompt"] for turn in turns] == ["最初问题", "改后的问题", ""]
    assert turns[-1]["continued"] and turns[-1]["answer"] == "公开回答"
    assert "model_snapshot" not in archive.text

    response = client.post(HISTORY, json=body)
    assert response.status_code == 201, response.text
    imported = response.json()["conversation_ids"][0]
    assert imported != session
    session_runs = [item for item in client.get(RUNS).json() if item["conversation_id"] == imported]
    assert len(session_runs) == 3 and all(item["imported"] for item in session_runs)
    events, _ = agui_events(client, session_runs[1]["id"])
    assert any(event.get("delta") == "公开回答" for event in events)
    assert client.get(f"/api/v1/agent/sessions/{imported}/history").json() == body
    run("after-import", "追问归档内容", conversation_id=imported)
    assert any("改后的问题" in item for item in seen["prompts"][-1])

    bad = client.post(HISTORY, json=body | {"version": 2})
    assert bad.status_code == 422
    assert len(client.get("/api/v1/agent/sessions").json()) == 2


def test_continue_after_stopping_partial_answer(client):
    configure(client)
    sent_partial = asyncio.Event()

    async def script(messages, _info):
        prompts = [str(part.content) for message in messages for part in message.parts
                   if isinstance(part, UserPromptPart)]
        if any("接着上一段公开回答" in prompt for prompt in prompts):
            yield "续写段落"
        else:
            yield "已输出的段落"
            sent_partial.set()
            await asyncio.sleep(30)

    install_model(client, script)
    response = client.post(RUNS, json={"request_id": "partial", "prompt": "给出田间记录方案"})
    run = response.json()["id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if sent_partial.is_set() and "已输出的段落" in client.get(f"{RUNS}/{run}/events").text:
            break
        time.sleep(0.025)
    else:
        pytest.fail("Partial response was not persisted")
    assert client.post(f"{RUNS}/{run}:cancel", json={"request_id": "stop-partial"}).status_code == 200
    assert wait_run(client, run)["status"] == "cancelled"
    continued = client.post(f"{RUNS}/{run}:continue", json={"request_id": "resume-partial", "answer": True})
    assert continued.status_code == 202, continued.text
    assert wait_run(client, continued.json()["id"])["status"] == "completed"


@pytest.mark.parametrize(("mode", "enabled"), [
    ("off", True),
    ("search", True),
    ("deep_search", True),
    ("deep_search", False),
])
def test_web_tool_scope_and_sources(client, monkeypatch, mode, enabled):
    configure(client)
    assert client.get("/api/v1/settings").json()["agent_web_search"] is True
    if not enabled:
        assert client.put("/api/v1/settings", json={"agent_web_search": False}).status_code == 200
    expected = {"search_web", "read_web_page"} if enabled else set()
    prompt = "阅读 https://example.com/report"
    observed = []
    url = "https://example.com/report"
    async def search(query):
        return {"provider": "DDGS", "results": [{"url": url, "title": query, "snippet": "公开来源"}]}

    monkeypatch.setattr(web, "_metasearch", search)
    async def page(target, offset):
        return {"url": target, "title": "资料页", "text": "网页正文", "next_offset": None}

    monkeypatch.setattr(web, "_page", page)

    async def script(messages, info):
        observed.append({item.name for item in info.function_tools} & {"search_web", "read_web_page"})
        if "read_web_page" in expected and not tool_results(messages):
            calls = {0: DeltaToolCall(name="read_web_page", json_args=json.dumps({"url": url}),
                                      tool_call_id="read-page")}
            if "search_web" in expected:
                calls[1] = DeltaToolCall(name="search_web", json_args='{"query":"水稻"}',
                                         tool_call_id="search-web")
            yield calls
        else:
            yield "已处理"

    install_model(client, script)
    response = client.post(RUNS, json={"request_id": "web", "prompt": prompt, "web_mode": mode})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed", run
    assert observed and all(actual == expected for actual in observed)
    events, _ = agui_events(client, run["id"])
    results = [item["content"] for item in events if item["type"] == "TOOL_CALL_RESULT"]
    if expected:
        assert any("网页正文" in result and url in result for result in results)


def test_reader_reads_local_network_pages_as_markdown_but_not_cloud_metadata():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    class Page(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            body = ("<html><head><title>内网 资料</title></head><body><h1>水稻株高</h1>"
                    "<p>见 <a href='https://example.com/a'>说明</a></p></body></html>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        page = asyncio.run(web._page(f"http://127.0.0.1:{server.server_port}/doc", 0))
    finally:
        server.shutdown()
        server.server_close()
    assert page["title"] == "内网 资料", page
    assert "水稻株高\n====" in page["text"] and "[说明](https://example.com/a)" in page["text"]
    metadata = asyncio.run(web._page("http://169.254.169.254/latest/meta-data/", 0))
    assert "error" in metadata and "text" not in metadata


def test_powerpoint_text_respects_presentation_order_and_paging(tmp_path):
    file = tmp_path / "中文 演示.pptx"
    with ZipFile(file, "w") as archive:
        archive.writestr("ppt/presentation.xml", """<p:presentation xmlns:p="p" xmlns:r="r">
        <p:sldIdLst><p:sldId r:id="rId2"/><p:sldId r:id="rId1"/></p:sldIdLst></p:presentation>""")
        def relation(n):
            return f'<Relationship Id="rId{n}" Type="rel/slide" Target="slides/slide{n}.xml"/>'
        archive.writestr("ppt/_rels/presentation.xml.rels",
                         f"<Relationships>{relation(1)}{relation(2)}</Relationships>")
        for number in (1, 2):
            archive.writestr(f"ppt/slides/slide{number}.xml",
                             f'<slide xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                             f"<a:p><a:r><a:t>记录 {number}</a:t></a:r></a:p></slide>")
    assert read_powerpoint(file) == {
        "pages": [{"page": 1, "text": "记录 2"}], "page_count": 2, "next_page": 2,
    }
    assert read_powerpoint(file, 2)["pages"][0]["text"] == "记录 1"


def test_web_tools_have_no_separate_call_quota(monkeypatch):
    async def metasearch(query):
        return {"query": query}

    monkeypatch.setattr(web, "_metasearch", metasearch)
    search = web.web_tools(lambda: True).tools["search_web"].function

    async def make_calls():
        for index in range(25):
            assert await search(str(index)) == {"query": str(index)}

    asyncio.run(make_calls())


def test_search_uses_deepseek_search_api_with_the_user_question(monkeypatch):
    real_client = httpx.AsyncClient
    status = {"code": 200}

    def provider(request: httpx.Request):
        assert str(request.url) == web.DEEPSEEK_SEARCH
        assert request.headers["Authorization"] == "Bearer fixture"
        assert json.loads(request.content) == {
            "query": "Gemini 4 release", "count": web.SEARCH_RESULTS, "ori_question": "联网搜索 Gemini 4 系列模型的最新信息",
        }
        return httpx.Response(status["code"], json={"results": [
            {"rerank_score": 2.2, "title": "Gemini 4 is almost ready", "url": "https://example.com/gemini-4",
             "snippet": "短摘要", "summary": "长摘要" * 400, "site_name": "Example", "date": "2026-11-18T00:00:00+00:00",
             "site_icon": "https://example.com/favicon.ico", "content": "", "authority": 3},
            {"title": "不可用链接", "url": "javascript:alert(1)", "snippet": "", "summary": ""},
        ]} if status["code"] == 200 else {"error": {"message": "x"}})

    monkeypatch.setattr(web.httpx, "AsyncClient",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(provider), **kwargs))

    async def unexpected(_query):
        raise AssertionError("A configured DeepSeek key must not fall back to metasearch")

    monkeypatch.setattr(web, "_metasearch", unexpected)
    search = web.web_tools(lambda: True, lambda: "fixture",
                           "联网搜索  Gemini 4 系列模型的最新信息").tools["search_web"].function
    result = asyncio.run(search(" Gemini   4 release "))
    assert result["provider"] == "DeepSeek" and len(result["results"]) == 1
    [item] = result["results"]
    assert item["url"] == "https://example.com/gemini-4" and item["snippet"] == "短摘要"
    assert len(item["summary"]) == 500 and item["published_at"].startswith("2026-11-18")
    assert item["icon_url"] == "https://example.com/favicon.ico" and item["score"] == 2.2
    status["code"] = 402
    assert asyncio.run(search("Gemini 4 release")) == {"error": "DeepSeek API 余额不足"}
    with pytest.raises(ModelRetry):
        asyncio.run(search("x" * 129))


def test_deepseek_tts_streams_chosen_voice_without_using_chat_provider_key(client, monkeypatch):
    configure(client)
    response = client.post("/api/v1/agent/tts", json={"text": "田间记录"})
    assert response.json()["code"] == "tts_key_missing"
    profile = {
        "id": "deepseek", "name": "DeepSeek", "base_url": "https://api.deepseek.com", "enabled": True,
        "selected_model_id": "deepseek-chat", "models": [{"model_id": "deepseek-chat", "enabled": False}],
    }

    def save_profile():
        result = client.put("/api/v1/agent/profiles", json={
            "profiles": [profile], "active_profile_id": "deepseek", "api_keys": {"deepseek": "fixture"},
        })
        assert result.status_code == 200
        return result.json()["deepseek_tts_available"]

    assert save_profile() is False
    assert client.post("/api/v1/agent/tts", json={"text": "田间记录"}).json()["code"] == "tts_key_missing"
    profile["models"][0]["enabled"] = True
    assert save_profile() is True
    real_client = httpx.AsyncClient

    def provider(request: httpx.Request):
        assert str(request.url) == tts.ENDPOINT
        assert request.headers["Authorization"] == "Bearer fixture"
        assert json.loads(request.content) == {
            "text": "田间记录", "voice_id": "tide", "format": "pcm", "filter_markdown": True,
        }
        return httpx.Response(200, content=b"\x00\x00\x01\x00")

    monkeypatch.setattr(tts.httpx, "AsyncClient",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(provider), **kwargs))
    settings = client.put("/api/v1/settings", json={"deepseek_tts_voice": "tide"})
    assert settings.json()["deepseek_tts_voice"] == "tide"
    response = client.post("/api/v1/agent/tts", json={"text": "田间记录"})
    assert response.status_code == 200 and response.content == b"\x00\x00\x01\x00"


def test_web_icon_keeps_svg_shapes_and_strips_active_content(client, monkeypatch):
    url = "https://example.com/icon.svg"
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12" onload="invalid()">
      <script>invalid()</script><image href="https://example.com/pixel" />
      <path d="M0 0 L10 10" fill="url(https://example.com/pixel)" />
      <circle cx="5" cy="5" r="4" fill="#123456" />
    </svg>"""
    monkeypatch.setattr(web, "_download", lambda *_args, **_kwargs: (url, "image/svg+xml", svg))
    web.site_icon.cache_clear()
    try:
        response = client.get("/api/v1/agent/web/icon", params={"url": url})
        assert response.status_code == 200 and response.headers["content-type"] == "image/svg+xml"
        assert b"circle" in response.content and b"viewBox" in response.content
        assert not any(value in response.content for value in (b"script", b"pixel", b"onload"))
    finally:
        web.site_icon.cache_clear()


def test_favicon_fallback_sends_only_public_hostname(monkeypatch):
    import io

    from PIL import Image

    output = io.BytesIO()
    Image.new("RGB", (16, 16), "#673ab7").save(output, format="PNG")
    fetched = []

    def download(url, **options):
        fetched.append((url, options))
        if len(fetched) == 1:
            raise web.WebError("网页返回 HTTP 404")
        return url, "image/png", output.getvalue()

    monkeypatch.setattr(web, "_download", download)
    web.site_icon.cache_clear()
    try:
        result = web.site_icon("https://example.com/favicon.ico?private=query")
        assert result and result[1] == "image/png"
        assert fetched[1][0] == "https://www.google.com/s2/favicons?domain=example.com&sz=32"
        assert "t2.gstatic.com" in fetched[1][1]["service_hosts"]
    finally:
        web.site_icon.cache_clear()


def test_result_table_publishes_a_durable_a2ui_surface(client):
    configure(client)
    calls = []

    async def script(messages, info):
        assert "call show_result_table once" in info.instructions
        if not tool_results(messages):
            yield {0: DeltaToolCall(
                name="show_result_table", json_args=json.dumps({
                    "title": "资料对照", "columns": ["资料", "用途"],
                    "rows": [{"cells": ["正射影像", "可见光观测"],
                              "source_url": "https://example.com/research"},
                             {"cells": ["数字地表模型", None]}],
                }), tool_call_id="present-result-table",
            )}
        else:
            calls.append(tool_results(messages)[-1].content)
            yield "重点是数据类型不同。"

    install_model(client, script)
    response = client.post(RUNS, json={"request_id": "table", "prompt": "比较正射影像和数字地表模型"})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed"
    assert calls[0]["status"] == "rendered"
    surface = run["a2ui_surfaces"]["result-table"]
    table = surface["components"]["root"]
    assert table["component"] == "DataTable"
    assert table["rows"][0]["source"] == "https://example.com/research"
    assert table["rows"][1]["col1"] is None
    events, _ = agui_events(client, run["id"])
    assert any(event["type"] == "ACTIVITY_SNAPSHOT" and event.get("activityType") == "a2ui"
               and event["content"]["surface_id"] == "result-table" for event in events)


def test_a2ui_recovers_provider_wrappers_seen_in_minimax():
    from app.agent.a2ui import RenderUiRequest, apply_messages

    saved = {}
    request = RenderUiRequest.model_validate({"surfaceId": "table", "version": 1, "messages": {"createSurface": {
        "surfaceId": "table", "components": {"item": [
            {"id": "root", "component": "Column", "children": [["grid"]]},
            {"id": "grid", "component": "DataTable",
             "columns": {"item": [{"key": "model", "label": "型号"}, {"key": "use", "label": "用途"}]},
             "rows": {"item": [{"item": ["A", "识别"]}, {"item": ["B", None]}]}},
        ]},
    }}})
    apply_messages(saved, request.messages, run_id="run", conversation_id="conversation")
    assert saved["table"].components["root"]["children"] == ["grid"]
    assert saved["table"].components["grid"]["rows"] == [
        {"model": "A", "use": "识别"}, {"model": "B", "use": None},
    ]
