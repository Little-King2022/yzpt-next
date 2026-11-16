"""Agentic workspace backend: organisation, titles, AG-UI, A2UI, memory, files, references, tasks.

Controlled FunctionModel fixtures drive the real Harness, tools and persistence; they verify
protocol and integration behaviour, not provider model quality.
"""

import base64
import io
import json
import time

from pydantic import TypeAdapter
from pydantic_ai.messages import ModelResponse, TextPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from test_agent_runtime import configure, wait_run


def _user_texts(messages) -> list[str]:
    return [str(part.content) for message in messages for part in message.parts
            if isinstance(part, UserPromptPart)]


def install_model(client, script, title="田间小区计数核查", seen=None):
    """script(messages, info) -> async iterator; title requests answer with a fixed title."""

    def title_function(messages, info):
        if seen is not None:
            seen.setdefault("title_requests", []).append(_user_texts(messages))
        return ModelResponse(parts=[TextPart(title)])

    async def stream(messages, info):
        if info.instructions and "Name this conversation" in info.instructions:
            yield title
            return
        if seen is not None:
            seen.setdefault("instructions", []).append(info.instructions or "")
            seen.setdefault("prompts", []).append(_user_texts(messages))
        async for item in script(messages, info):
            yield item

    client.app.state.agent_runtime.model_factory = lambda _config: FunctionModel(
        function=title_function, stream_function=stream,
    )


def tool_results(messages):
    return [part for msg in messages for part in msg.parts if isinstance(part, ToolReturnPart)]


def agui_events(client, run_id, after=0):
    response = client.get(f"/api/v1/agent/runs/{run_id}/agui", params={"after": after})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events, ids = [], []
    for block in response.text.split("\n\n"):
        lines = [line for line in block.splitlines() if line and not line.startswith(":")]
        data = [line[6:] for line in lines if line.startswith("data: ")]
        if data:
            events.append(json.loads(data[0]))
            ids += [int(line[4:]) for line in lines if line.startswith("id: ")]
    return events, ids


def validate_agui(events):
    """Validate against the official ag_ui schema and core lifecycle ordering rules."""
    from ag_ui.core import Event

    adapter = TypeAdapter(Event)
    for event in events:
        adapter.validate_python(event)
    assert events[0]["type"] in ("RUN_STARTED", "RUN_ERROR")
    terminal = [index for index, event in enumerate(events)
                if event["type"] in ("RUN_FINISHED", "RUN_ERROR")]
    assert terminal and terminal[-1] == len(events) - 1
    open_messages, open_tools = set(), set()
    for event in events:
        kind = event["type"]
        if kind == "TEXT_MESSAGE_START":
            open_messages.add(event["messageId"])
        elif kind in ("TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"):
            assert event["messageId"] in open_messages
            if kind == "TEXT_MESSAGE_END":
                open_messages.discard(event["messageId"])
        elif kind == "TOOL_CALL_START":
            open_tools.add(event["toolCallId"])
        elif kind in ("TOOL_CALL_ARGS", "TOOL_CALL_END"):
            assert event["toolCallId"] in open_tools
            if kind == "TOOL_CALL_END":
                open_tools.discard(event["toolCallId"])
    assert not open_messages and not open_tools


def test_agui_stream_title_and_tasks(client, observation):
    configure(client)
    identifier = observation["observation"]["id"]
    seen: dict = {}

    async def script(messages, _info):
        if not tool_results(messages):
            yield {0: DeltaToolCall(name="read_observation",
                                    json_args=json.dumps({"observation_id": identifier}),
                                    tool_call_id="call-observation")}
        else:
            yield "观测已读取"

    install_model(client, script, seen=seen)
    response = client.post("/api/v1/agent/runs", json={
        "request_id": "agui-1", "prompt": "检查当前观测有哪些影像",
        "references": [{"type": "observation", "id": identifier}],
    })
    assert response.status_code == 202, response.text
    created = response.json()
    assert created["observation_id"] == identifier  # bound from the single observation reference
    assert created["references"][0]["label"] == "测试观测"
    run = wait_run(client, created["id"])
    assert run["status"] == "completed", run
    assert "<references>" in seen["prompts"][0][-1] and identifier in seen["prompts"][0][-1]

    events, ids = agui_events(client, run["id"])
    validate_agui(events)
    # Producer evidence for the Vue AG-UI consumer test (copied to tests/fixtures after review).
    from pathlib import Path

    fixture = Path(__file__).resolve().parents[2] / "artifacts" / "agentic-agui-fixture.sse"
    fixture.parent.mkdir(exist_ok=True)
    fixture.write_bytes(client.get(f"/api/v1/agent/runs/{run['id']}/agui").content)
    kinds = [event["type"] for event in events]
    assert kinds[0] == "RUN_STARTED" and kinds[-1] == "RUN_FINISHED"
    assert events[0]["threadId"] == run["conversation_id"] and events[0]["runId"] == run["id"]
    assert "TOOL_CALL_START" in kinds and "TOOL_CALL_RESULT" in kinds
    assert "观测已读取" in "".join(e.get("delta", "") for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert not any(kind.startswith("REASONING") for kind in kinds)
    assert ids == sorted(ids)
    # Replay resumes strictly after the durable cursor.
    tail, tail_ids = agui_events(client, run["id"], after=ids[2])
    assert tail == events[3:] and tail_ids == ids[3:]

    tasks = client.get(f"/api/v1/agent/runs/{run['id']}/tasks").json()
    assert [task["id"] for task in tasks] == ["call-observation"]
    assert tasks[0]["status"] == "succeeded" and tasks[0]["tool_name"] == "read_observation"
    assert tasks[0]["input"] == {"observation_id": identifier}
    assert tasks[0]["started_at"] and tasks[0]["finished_at"]

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        session = next(item for item in client.get("/api/v1/agent/sessions").json()
                       if item["id"] == run["conversation_id"])
        if session["title_source"] == "auto":
            break
        time.sleep(0.05)
    assert session["title"] == "田间小区计数核查" and session["title_source"] == "auto"
    # A manual title is never replaced by regeneration of another automatic title.
    renamed = client.patch(f"/api/v1/agent/sessions/{session['id']}", json={"title": "我的命名"})
    assert renamed.json()["title_source"] == "manual"
    client.app.state.agent_runtime.titles.schedule(run, None)
    time.sleep(0.2)
    assert next(item for item in client.get("/api/v1/agent/sessions").json()
                if item["id"] == session["id"])["title"] == "我的命名"


def test_folders_and_conversation_lifecycle(client, observation):
    configure(client)

    async def script(_messages, _info):
        yield "完成"

    install_model(client, script)
    run = wait_run(client, client.post("/api/v1/agent/runs", json={
        "request_id": "folder-run", "prompt": "整理会话"}).json()["id"])
    conversation = run["conversation_id"]
    folder = client.post("/api/v1/agent/folders", json={"name": "玉米 2025"})
    assert folder.status_code == 201, folder.text
    folder_id = folder.json()["id"]
    moved = client.patch(f"/api/v1/agent/sessions/{conversation}",
                         json={"folder_id": folder_id, "move": True}).json()
    assert moved["folder_id"] == folder_id
    assert client.put(f"/api/v1/agent/folders/{folder_id}", json={"name": "玉米 2026"}).json()["name"] == "玉米 2026"
    snapshot = client.get("/api/v1/agent/snapshot").json()
    assert snapshot["folders"][0]["name"] == "玉米 2026"
    removed = client.patch(f"/api/v1/agent/sessions/{conversation}", json={"folder_id": None, "move": True})
    assert removed.json()["folder_id"] is None
    client.patch(f"/api/v1/agent/sessions/{conversation}", json={"folder_id": folder_id, "move": True})
    assert client.delete(f"/api/v1/agent/folders/{folder_id}").json()["moved_sessions"] == 1
    session = next(item for item in client.get("/api/v1/agent/sessions").json() if item["id"] == conversation)
    assert session["folder_id"] is None
    assert client.patch(f"/api/v1/agent/sessions/{conversation}",
                        json={"folder_id": "missing", "move": True}).status_code == 404
    assert client.delete(f"/api/v1/agent/sessions/{conversation}").json()["deleted"]
    assert all(item["id"] != conversation for item in client.get("/api/v1/agent/sessions").json())
    # Runs remain as audit evidence after the conversation is removed from the list.
    assert client.get("/api/v1/agent/runs/" + run["id"]).status_code == 200


def test_a2ui_surface_validation_and_actions(client, observation):
    configure(client)
    surface = {"version": "1.0", "createSurface": {
        "surfaceId": "pick", "catalogId": "yzpt://a2ui/catalog/v1", "title": "选择观测",
        "components": [
            {"id": "root", "component": "Column", "children": ["metric", "choice", "go"]},
            {"id": "metric", "component": "Metric", "label": "小区", "value": {"@path": "/count"}},
            {"id": "choice", "component": "ChoicePicker", "label": "观测",
             "options": [{"label": "R01", "value": "a"}], "value": {"@path": "/selected"},
             "variant": "mutuallyExclusive"},
            {"id": "go_label", "component": "Text", "text": "确认"},
            {"id": "go", "component": "Button", "child": "go_label", "variant": "primary",
             "action": {"event": {"name": "confirm_observation",
                                  "context": {"selected": {"@path": "/selected"}}}}},
        ], "dataModel": {"count": 120, "selected": []}}}
    calls = []

    async def script(messages, _info):
        results = tool_results(messages)
        if not results:
            # First attempt references an unknown child and must be rejected with feedback.
            bad = json.loads(json.dumps(surface))
            bad["createSurface"]["components"][0]["children"].append("ghost")
            calls.append("bad")
            yield {0: DeltaToolCall(name="render_ui", json_args=json.dumps({"messages": [bad]}),
                                    tool_call_id="ui-bad")}
        elif len(calls) == 1:
            calls.append("good")
            yield {0: DeltaToolCall(name="render_ui", json_args=json.dumps({"messages": [surface]}),
                                    tool_call_id="ui-good")}
        else:
            yield "请选择"

    install_model(client, script)
    run = wait_run(client, client.post("/api/v1/agent/runs", json={
        "request_id": "a2ui", "prompt": "让我选观测"}).json()["id"])
    assert run["status"] == "completed", run
    assert calls == ["bad", "good"]
    surfaces = client.get(f"/api/v1/agent/runs/{run['id']}/surfaces").json()
    assert len(surfaces) == 1 and surfaces[0]["actions"] == ["confirm_observation"]
    events, _ = agui_events(client, run["id"])
    validate_agui(events)
    activity = [event for event in events if event["type"] == "ACTIVITY_SNAPSHOT"
                and event["activityType"] == "a2ui"]
    assert len(activity) == 1 and activity[0]["content"]["surface_id"] == "pick"
    start = next(i for i, e in enumerate(events) if e["type"] == "TOOL_CALL_START" and e["toolCallId"] == "ui-good")
    assert events.index(activity[0]) > start

    undeclared = client.post(f"/api/v1/agent/runs/{run['id']}/a2ui/pick/actions", json={
        "request_id": "x1", "name": "delete_everything", "source_component_id": "go"})
    assert undeclared.status_code == 403
    wrong_source = client.post(f"/api/v1/agent/runs/{run['id']}/a2ui/pick/actions", json={
        "request_id": "x2", "name": "confirm_observation", "source_component_id": "metric"})
    assert wrong_source.status_code == 403

    async def follow(messages, _info):
        yield "已收到选择"

    install_model(client, follow)
    accepted = client.post(f"/api/v1/agent/runs/{run['id']}/a2ui/pick/actions", json={
        "request_id": "x3", "name": "confirm_observation", "source_component_id": "go",
        "context": {"selected": ["a"]}})
    assert accepted.status_code == 202, accepted.text
    successor = wait_run(client, accepted.json()["id"])
    assert successor["conversation_id"] == run["conversation_id"]
    assert successor["prompt"].startswith("[A2UI action]") and "confirm_observation" in successor["prompt"]


def test_a2ui_rejects_untrusted_content():
    from app.agent.a2ui import apply_messages

    def attempt(component):
        return apply_messages({}, [{"version": "1.0", "createSurface": {
            "surfaceId": "s", "components": [{"id": "root", "component": "Column", "children": ["x"]},
                                             component | {"id": "x"}]}}], run_id="r", conversation_id="c")

    import pytest

    for component in (
        {"component": "Html", "html": "<script>"},
        {"component": "Text", "text": "a", "onClick": "alert(1)"},
        {"component": "Image", "url": "https://tracker.example/pixel.png"},
        {"component": "Text", "text": {"@call": "openUrl", "args": {"url": "https://x"}}},
        {"component": "Button", "child": "root", "action": {"functionCall": {"call": "openUrl"}}},
    ):
        with pytest.raises(ValueError):
            attempt(component)
    ok = attempt({"component": "Image", "url": "attachment:ABC", "description": "预览"})
    assert ok[0].components["x"]["url"] == "attachment:ABC"


def test_memory_api_tools_and_bounded_recall(client, observation):
    configure(client)
    created = client.post("/api/v1/agent/memories", json={
        "content": "用户偏好：小区计数回答先给当前观测，再给项目合计", "kind": "preference",
        "scope": "user", "tags": ["计数"]})
    assert created.status_code == 201, created.text
    memory_id = created.json()["id"]
    for index in range(30):
        client.post("/api/v1/agent/memories", json={"content": f"无关记录 {index} 关于灌溉排程", "scope": "workspace"})
    assert client.get("/api/v1/agent/memories", params={"q": "小区计数"}).json()[0]["id"] == memory_id
    seen: dict = {}

    async def script(messages, _info):
        results = tool_results(messages)
        if not results:
            yield {0: DeltaToolCall(name="save_memory", json_args=json.dumps({
                "content": "测试项目的 R01 观测使用 EPSG:32650", "kind": "fact", "scope": "workspace"}),
                tool_call_id="mem-save")}
        else:
            yield "已记住"

    install_model(client, script, seen=seen)
    run = wait_run(client, client.post("/api/v1/agent/runs", json={
        "request_id": "memory-run", "prompt": "当前一共有多少个数字小区计数"}).json()["id"])
    assert run["status"] == "completed", run
    instructions = seen["instructions"][0]
    assert "用户偏好：小区计数回答" in instructions
    assert instructions.count("无关记录") <= 5  # recall is bounded, never the whole store
    saved = client.get("/api/v1/agent/memories", params={"q": "EPSG"}).json()
    assert saved and saved[0]["source"]["actor"] == "agent" and saved[0]["scope"] == "workspace"
    invalid = client.patch(f"/api/v1/agent/memories/{memory_id}", json={"status": "invalidated"})
    assert invalid.json()["status"] == "invalidated"
    assert all(item["id"] != memory_id for item in client.get(
        "/api/v1/agent/memories", params={"status": "active"}).json())
    assert client.delete(f"/api/v1/agent/memories/{memory_id}").json()["deleted"]
    assert client.get(f"/api/v1/agent/memories/{memory_id}").status_code == 404
    assert client.put("/api/v1/agent/memory/settings", json={
        "enabled": True, "auto_recall": False, "agent_write": False}).json()["auto_recall"] is False


def test_attachments_lazy_inspection(client, observation, tmp_path):
    from PIL import Image

    image = io.BytesIO()
    Image.new("RGB", (64, 40), (20, 120, 40)).save(image, format="PNG")
    uploaded = client.post("/api/v1/agent/attachments:upload", json={
        "name": "叶片 照片.png", "media_type": "image/png",
        "data_base64": base64.b64encode(image.getvalue()).decode()})
    assert uploaded.status_code == 201, uploaded.text
    photo = uploaded.json()
    assert photo["kind"] == "image" and photo["metadata"]["width"] == 64
    preview = client.get(f"/api/v1/agent/attachments/{photo['id']}/preview.png")
    assert preview.status_code == 200 and preview.content[:4] == b"\x89PNG"
    assert client.post("/api/v1/agent/attachments:upload", json={
        "name": "run.exe", "data_base64": base64.b64encode(b"MZ").decode()}).status_code == 415

    import geopandas as gpd
    from shapely.geometry import box

    folder = tmp_path / "矢量 数据"
    folder.mkdir()
    frame = gpd.GeoDataFrame({"plot": ["P001", "P002"], "yield": [1.5, 2.0]},
                             geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1)], crs="EPSG:32650")
    frame.to_file(folder / "小区.shp")
    (folder / "小区.geojson").write_text(frame.to_crs(4326).to_json(), encoding="utf-8")
    access = client.app.state.access
    unregistered = client.post("/api/v1/agent/attachments", json={"paths": [str(folder / "小区.shp")]})
    assert unregistered.status_code == 403
    for name in ("小区.shp", "小区.geojson"):
        access.grant(str(folder / name))
    registered = client.post("/api/v1/agent/attachments", json={
        "paths": [str(folder / "小区.shp"), str(folder / "小区.geojson")]})
    assert registered.status_code == 201, registered.text
    shapefile, geojson = registered.json()
    assert shapefile["kind"] == "shapefile"
    assert {member["name"] for member in shapefile["members"]} >= {"小区.shp", "小区.shx", "小区.dbf", "小区.prj"}
    assert shapefile["metadata"]["features"] == 2 and "plot" in shapefile["metadata"]["fields"]
    assert geojson["kind"] == "geojson" and geojson["metadata"]["features"] == 2

    configure(client)
    seen: dict = {}

    async def script(messages, _info):
        results = tool_results(messages)
        if not results:
            yield {0: DeltaToolCall(name="read_vector_attributes", json_args=json.dumps(
                {"attachment_id": shapefile["id"], "limit": 5}), tool_call_id="vec")}
        else:
            seen["rows"] = results[-1].content
            yield "读取完成"

    install_model(client, script, seen=seen)
    run = wait_run(client, client.post("/api/v1/agent/runs", json={
        "request_id": "attach-run", "prompt": "看看这个矢量", "attachment_ids": [shapefile["id"], photo["id"]],
    }).json()["id"])
    assert run["status"] == "completed", run
    prompt = seen["prompts"][0][-1]
    assert "<attachments>" in prompt and shapefile["id"] in prompt
    assert "P001" not in prompt  # contents are not pushed into the prompt
    assert [row["plot"] for row in seen["rows"]["rows"]] == ["P001", "P002"]
    assert run["attachments"][0]["id"] == shapefile["id"]
    linked = client.get(f"/api/v1/agent/attachments/{shapefile['id']}").json()
    assert run["id"] in linked["run_ids"]


def test_reference_search_and_validation(client, observation):
    found = client.get("/api/v1/agent/references", params={"q": "测试观测"}).json()
    assert found[0]["type"] == "observation" and found[0]["id"] == observation["observation"]["id"]
    assert found[0]["parent_label"] == "测试实验"
    experiments = client.get("/api/v1/agent/references", params={"types": "experiment"}).json()
    assert [item["type"] for item in experiments] == ["experiment"]
    configure(client)
    missing = client.post("/api/v1/agent/runs", json={
        "request_id": "bad-ref", "prompt": "x", "references": [{"type": "observation", "id": "nope"}]})
    assert missing.status_code == 404 and missing.json()["code"] == "reference_not_found"


def test_execution_log_pages(client):
    from app.agent.tasks import read_log

    ws = client.app.state.workspace
    directory = ws.require() / "results" / "agent" / "RUN1" / "EXEC1"
    directory.mkdir(parents=True)
    text = ("中文输出行\n" * 5000).encode("utf-8")
    (directory / "stdout.log").write_bytes(text)
    (directory / "stderr.log").write_bytes(b"warning\n")
    pages, offset = [], 0
    while offset is not None:
        page = read_log(ws, "RUN1", "EXEC1", "stdout", offset, 4096)
        pages.append(page.text)
        offset = page.next_offset
    assert "".join(pages).encode("utf-8") == text
    assert read_log(ws, "RUN1", "EXEC1", "stderr").text == "warning\n"
    import pytest

    from app.core import UserError
    with pytest.raises(UserError):
        read_log(ws, "RUN1", "..", "stdout")


def test_legacy_runs_convert_to_valid_agui():
    from app.agent.agui import legacy_events

    events = legacy_events({"id": "r", "conversation_id": "c"}, [
        {"type": "start"}, {"type": "text-start", "id": "t1"},
        {"type": "text-delta", "id": "t1", "delta": "你好"}, {"type": "text-end", "id": "t1"},
        {"type": "tool-input-available", "toolCallId": "k", "toolName": "read_plan", "input": {}},
        {"type": "tool-output-available", "toolCallId": "k", "output": {"ok": True}},
        {"type": "finish"},
    ])
    validate_agui(events)
    assert [event["type"] for event in events][-1] == "RUN_FINISHED"


def test_agentic_home_without_open_project(client, observation):
    project_path = client.get("/api/v1/workspace").json()["path"]
    configure(client)
    assert client.post("/api/v1/workspace/close").status_code == 200
    snapshot = client.get("/api/v1/agent/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    seen: dict = {}

    async def script(messages, info):
        results = tool_results(messages)
        if not results:
            yield {0: DeltaToolCall(name="list_recent_projects", json_args="{}", tool_call_id="recent")}
        elif len(results) == 1:
            seen["recent"] = results[-1].content
            surface = {"version": "1.0", "createSurface": {"surfaceId": "projects", "components": [
                {"id": "root", "component": "EntityLink", "entityType": "project",
                 "entityId": seen["recent"][0]["path"], "label": seen["recent"][0]["name"]}]}}
            yield {0: DeltaToolCall(name="render_ui", json_args=json.dumps({"messages": [surface]}),
                                    tool_call_id="ui")}
        else:
            seen["tools"] = [tool for tool in info.function_tools]
            yield "最近的项目已列出"

    install_model(client, script, seen=seen)
    home = client.app.state.home_runtime
    home.model_factory = client.app.state.agent_runtime.model_factory
    response = client.post("/api/v1/agent/runs", json={"request_id": "home-1", "prompt": "打开我最近的项目"})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed", run
    assert seen["recent"][0]["path"] == project_path and seen["recent"][0]["name"] == "测试项目"
    assert seen["recent"][0]["experiment_count"] == 1
    names = {tool.name for tool in seen["tools"]}
    assert "list_recent_projects" in names and "read_workspace_context" not in names
    assert "No project is open" in seen["instructions"][0]
    assert client.get(f"/api/v1/agent/runs/{run['id']}/surfaces").json()[0]["components"]["root"]["entityType"] == "project"
    home_sessions = client.get("/api/v1/agent/sessions").json()
    assert [item["id"] for item in home_sessions] == [run["conversation_id"]]
    # The home workspace is private: not a recent project, and project conversations stay apart.
    settings = client.get("/api/v1/settings").json()
    assert all("agentic-home" not in item for item in settings["recent"])
    client.app.state.access.grant(project_path)
    assert client.post("/api/v1/workspace/open", json={"path": project_path}).status_code == 200
    assert all(item["id"] != run["conversation_id"] for item in client.get("/api/v1/agent/sessions").json())
    # Global conversations stay reachable from an open project through the scope header.
    scoped = {"X-Agent-Scope": "home"}
    assert [item["id"] for item in client.get("/api/v1/agent/sessions", headers=scoped).json()] == [
        run["conversation_id"]]
    assert client.get(f"/api/v1/agent/runs/{run['id']}", headers=scoped).json()["status"] == "completed"
    assert client.get(f"/api/v1/agent/runs/{run['id']}").status_code == 404


def test_agent_creates_and_requests_open_project(client, tmp_path):
    configure(client)
    assert client.post("/api/v1/workspace/close").status_code == 200
    folder = tmp_path / "2025ycxm"
    args = {"name": "2025盐城小麦实验", "region_code": "320900", "folder": str(folder)}

    async def script(messages, info):
        if not tool_results(messages):
            yield {0: DeltaToolCall(name="create_project", json_args=json.dumps(args),
                                    tool_call_id="create")}
        else:
            yield "项目将自动打开"

    install_model(client, script)
    home = client.app.state.home_runtime
    home.model_factory = client.app.state.agent_runtime.model_factory
    response = client.post("/api/v1/agent/runs", json={"request_id": "create-1", "prompt": "新建项目"})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed", (run["error_code"], run["message"])
    assert (folder / "yzpt.db").is_file()
    requests = [event for event in agui_events(client, run["id"])[0]
                if event.get("activityType") == "project_open"]
    assert requests and requests[0]["content"] == {"path": str(folder.resolve()), "name": args["name"]}
    # Creating does not switch the workspace or change the restored project.
    assert client.get("/api/v1/workspace").json()["path"] is None


def test_a2ui_accepts_model_envelope_variants_and_chart():
    """Envelope spellings seen from MiniMax-M3.1 in real runs; component validation stays strict."""
    from app.agent.a2ui import apply_messages

    chart = [{"id": "root", "component": "Column", "children": ["bars", "go"]},
             {"id": "bars", "component": "BarChart", "data": {"@path": "/rows"},
              "labelKey": "cat", "valueKey": "val", "unit": "cm"},
             {"id": "go", "component": "Button", "text": "重新生成",
              "action": {"event": {"name": "regenerate"}}}]
    model = {"rows": [{"cat": "小区 1", "val": 92.4}, {"cat": "小区 2", "val": 57.3}]}
    variants = [
        [{"version": 1.0, "createSurface": {"surfaceId": "a", "components": chart, "dataModel": model}}],
        [{"createSurface": {"version": 1.0, "surfaceId": "b", "components": chart, "dataModel": model}}],
        [{"catalogId": "yzpt://a2ui/catalog/v1", "components": chart, "dataModel": model}],
        {"version": "1", "createSurface": {"surfaceId": "d", "components": chart, "dataModel": model}},
    ]
    for messages in variants:
        surface = apply_messages({}, messages, run_id="r", conversation_id="c")[0]
        assert surface.components["bars"]["component"] == "BarChart"
        assert surface.actions == ["regenerate"]
    import pytest

    with pytest.raises(ValueError, match="unsupported A2UI version"):
        apply_messages({}, [{"version": "0.8", "createSurface": {"surfaceId": "x", "components": chart}}],
                       run_id="r", conversation_id="c")
    with pytest.raises(ValueError, match="child .* or text"):
        apply_messages({}, [{"createSurface": {"surfaceId": "y", "components": [
            {"id": "root", "component": "Button", "action": {"event": {"name": "go"}}}]}}],
            run_id="r", conversation_id="c")


def test_repeated_invalid_render_ui_does_not_abort_run(client, observation):
    """Previously the second rejected surface exhausted the tool retry budget and failed the run."""
    configure(client)
    attempts = []

    async def script(messages, _info):
        results = tool_results(messages)
        if len(results) < 3:
            attempts.append(len(results))
            bad = {"version": 1.0, "createSurface": {"surfaceId": "s", "components": [
                {"id": "root", "component": "Column", "children": ["missing"]}]}}
            yield {0: DeltaToolCall(name="render_ui", json_args=json.dumps({"messages": [bad]}),
                                    tool_call_id=f"bad-{len(results)}")}
        elif len(results) == 3:
            good = {"version": 1.0, "createSurface": {"surfaceId": "s", "components": [
                {"id": "root", "component": "BarChart", "data": [{"label": "A", "value": 1}]}]}}
            yield {0: DeltaToolCall(name="render_ui", json_args=json.dumps({"messages": [good]}),
                                    tool_call_id="good")}
        else:
            yield "已渲染"

    install_model(client, script)
    run = wait_run(client, client.post("/api/v1/agent/runs", json={
        "request_id": "retry-ui", "prompt": "画一个柱状图"}).json()["id"])
    assert run["status"] == "completed", run
    assert attempts == [0, 1, 2]
    surfaces = client.get(f"/api/v1/agent/runs/{run['id']}/surfaces").json()
    assert surfaces[0]["components"]["root"]["component"] == "BarChart"
    events, _ = agui_events(client, run["id"])
    rejected = [e for e in events if e["type"] == "TOOL_CALL_RESULT" and e["toolCallId"].startswith("bad-")]
    assert len(rejected) == 3 and all("Invalid A2UI" in e["content"] for e in rejected)


def test_tool_retry_exhaustion_is_not_reported_as_connection_failure():
    from pydantic_ai.exceptions import UnexpectedModelBehavior

    from app.agent.runtime import classify_model_error

    code, status, message = classify_model_error(UnexpectedModelBehavior("Tool 'x' exceeded max retries count of 1"))
    assert code == "model_behavior_invalid" and status == "failed" and "连接" not in message


def test_a2ui_component_shape_variants_and_precise_errors():
    import pytest

    from app.agent.a2ui import apply_messages

    keyed = {"root": {"component": "Column", "children": ["t"]}, "t": {"component": "Text", "text": "a"}}
    surface = apply_messages({}, [{"createSurface": {"surfaceId": "k", "components": keyed}}],
                             run_id="r", conversation_id="c")[0]
    assert set(surface.components) == {"root", "t"}
    as_text = [json.dumps({"id": "root", "component": "Text", "text": "b"})]
    assert apply_messages({}, [{"createSurface": {"surfaceId": "j", "components": as_text}}],
                          run_id="r", conversation_id="c")[0].components["root"]["text"] == "b"
    with pytest.raises(ValueError, match=r"components\[1\] must be an object .* got int"):
        apply_messages({}, [{"createSurface": {"surfaceId": "e", "components": [
            {"id": "root", "component": "Text", "text": "x"}, 3]}}], run_id="r", conversation_id="c")


def test_provider_stream_error_is_classified_as_service_error():
    from pydantic_ai.exceptions import ModelAPIError

    from app.agent.runtime import classify_model_error

    code, _, message = classify_model_error(ModelAPIError("minimax", "Internal server error"))
    assert code == "model_service_error" and "配置" not in message
