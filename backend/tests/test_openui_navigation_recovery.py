"""OpenUI program recovery and Classic navigation surfaces."""
import json
from types import SimpleNamespace

import pytest
from pydantic_ai.models.function import DeltaToolCall
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import install_model, tool_results

from app.agent.classic_navigation import select_classic_targets
from app.agent.openui import MAX_SURFACES, SurfaceView, openui_tools, publish_program


def test_program_limit_keeps_replacements_and_monotonic_versions():
    surfaces = {f"s{i}": SurfaceView(surface_id=f"s{i}", run_id="r", conversation_id="c",
        program="root = Stack([])", updated_at="now", version=3) for i in range(MAX_SURFACES)}
    result = publish_program(surfaces, surface_id="s0", program='root = Stack([t])\nt = Text("替换")',
                             title=None, run_id="r", conversation_id="c")
    assert result.version == 4 and len(surfaces) == MAX_SURFACES
    with pytest.raises(ValueError, match="too many surfaces"):
        publish_program(surfaces, surface_id="new", program="root = Stack([])", title=None,
                        run_id="r", conversation_id="c")


def test_recovery_reports_actual_issues_example_and_repeated_error_without_publishing():
    saved, published = [], []
    store = SimpleNamespace(load=lambda _: {}, save=lambda *args: saved.append(args))
    ctx = SimpleNamespace(tool_call_id="call", deps=SimpleNamespace(check_binding=lambda: None, run_id="r",
                                                                    conversation_id="c"))
    render = openui_tools(store, lambda *args: published.append(args)).tools["render_ui"].function
    bad = 'root = Stack([tabs])\ntabs = Tabs([Tab("试验", [link])], "extra")'
    first, second = render(ctx, bad), render(ctx, bad)
    assert first["status"] == "invalid" and second["same_error_count"] == 2
    codes = {issue["code"] for issue in first["recovery"]["issues"]}
    assert {"excess-args", "unresolved"} <= codes
    assert first["recovery"]["example"].startswith("root = Stack(")
    assert "show_classic_pages" in first["recovery"]["navigation"]
    assert saved == published == []


def test_render_ui_description_carries_the_generated_library_prompt():
    tool = openui_tools(None, None).tools["render_ui"]
    assert "root = Stack(" in tool.description and "ClassicLink(page:" in tool.description
    assert "openui-lang" in tool.description


def test_navigation_inventory_returns_only_bounded_table_targets_without_dataset_details(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    ws.add("dataset", {"name": "影像", "kind": "raster", "meta": {"large": "not returned"}}, obs)
    for index in range(51):
        ws.add("dataset", {"name": f"表格{index}", "kind": "table", "path_rel": "private.csv"}, obs)
    ctx = SimpleNamespace(deps=SimpleNamespace(check_binding=lambda: None, workspace=ws))
    listing = openui_tools(None, None).tools["list_classic_pages"].function
    assert "table_datasets" not in listing(ctx)
    first, second = listing(ctx, True), listing(ctx, True, 50)
    assert first["counts"]["table_datasets"] == 51 and first["next_offset"] == 50
    assert len(first["table_datasets"]) == 50 and len(second["table_datasets"]) == 1
    assert second["next_offset"] is None and first["rendered"] == []
    assert all(set(row) == {"id", "name", "parent_id"} for row in first["table_datasets"])


def test_page_selectors_resolve_actual_ids_and_report_missing_prerequisites(client, observation):
    ws = client.app.state.workspace
    targets, unavailable = select_classic_targets(ws, ["overview", "map", "attributes", "table", "tasks"])
    assert unavailable == ["table"]
    assert targets[0].experiment_id == observation["experiment"]["id"]
    assert all(item.observation_id == observation["observation"]["id"] for item in targets if item.page in {"map", "attributes"})
    assert len(targets) == 4


def test_harness_recovers_missing_observation_id_then_renders_by_page_selector(client, observation):
    configure(client)
    stage = 0

    async def script(messages, _info):
        nonlocal stage
        stage += 1
        if stage == 1:
            yield {0: DeltaToolCall(name="read_observation", tool_call_id="typo", json_args='{"observation_id":"typo"}')}
        elif stage == 2:
            yield {0: DeltaToolCall(name="show_classic_pages", tool_call_id="selectors", json_args='{"pages":["map","attributes","table","tasks"]}')}
        else:
            yield "已提供入口，当前没有表格数据"

    install_model(client, script)
    run = wait_run(client, client.post("/api/v1/agent/runs", json={
        "request_id": "recover-typo", "prompt": "生成页面按钮"}).json()["id"])
    assert run["status"] == "completed", run
    surfaces = client.get(f"/api/v1/agent/runs/{run['id']}/surfaces").json()
    assert len(surfaces) == 1
    program = surfaces[0]["program"]
    assert program.count("ClassicLink(") == 3
    assert 'ClassicLink("map", ' in program and observation["observation"]["id"] in program


def test_harness_batch_validates_all_targets_and_replaces_without_duplicate_surfaces(client, observation):
    configure(client)
    experiment, obs = observation["experiment"]["id"], observation["observation"]["id"]
    links = [{"page": "overview", "experiment_id": experiment, "label": "试验"},
             {"page": "map", "observation_id": obs, "label": "地图"},
             {"page": "attributes", "observation_id": obs, "label": "小区属性"},
             {"page": "tasks", "label": "作业"}]
    bad = links + [{"page": "map", "observation_id": "missing"}]
    seen = []

    async def script(messages, _info):
        nonlocal seen
        seen = [r.content for r in tool_results(messages) if r.tool_name == "show_classic_pages"]
        if len(seen) < 3:
            yield {0: DeltaToolCall(name="show_classic_pages", tool_call_id=f"batch-{len(seen)}",
                json_args=json.dumps({"links": bad if not seen else links, "title": "页面入口"}))}
        else:
            yield "已提供入口"

    install_model(client, script)
    run = wait_run(client, client.post("/api/v1/agent/runs", json={
        "request_id": "batch-links", "prompt": "生成可点击的跳转按钮"}).json()["id"])
    assert run["status"] == "completed", run
    assert seen[0]["invalid_index"] == 4 and seen[0]["rendered"] == []
    assert all(result["link_count"] == 4 for result in seen[1:])
    surfaces = client.get(f"/api/v1/agent/runs/{run['id']}/surfaces").json()
    assert len(surfaces) == 1 and surfaces[0]["version"] == 2
    assert surfaces[0]["program"].count("ClassicLink(") == 4
    tasks = client.get(f"/api/v1/agent/runs/{run['id']}/tasks").json()
    assert tasks[0]["status"] == "failed" and tasks[1]["status"] == "succeeded"
    entries = client.get("/api/v1/agent/library").json()["entries"]
    assert {"show_classic_page", "show_classic_pages", "render_ui"} <= {row["name"] for row in entries}


def test_replay_serves_legacy_a2ui_activity_as_openui_and_drops_drafts():
    from app.agent.agui import _current

    legacy = {"type": "ACTIVITY_SNAPSHOT", "messageId": "a2ui:nav", "activityType": "a2ui", "replace": True,
              "content": {"surface_id": "nav", "run_id": "r", "conversation_id": "c", "version": 1,
                          "updated_at": "now", "deleted": False, "data_model": {},
                          "components": {"root": {"id": "root", "component": "ClassicLink", "page": "tasks",
                                                  "workspaceId": "ws", "label": "作业"}}}}
    converted = _current(legacy)
    assert converted["activityType"] == "openui" and converted["messageId"] == "openui:nav"
    assert converted["content"]["program"] == 'root = Stack([ClassicLink("tasks", "ws", "作业")])'
    assert _current({"type": "ACTIVITY_SNAPSHOT", "messageId": "d", "activityType": "a2ui-draft", "content": {}}) is None
    text = {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "x"}
    assert _current(text) is text
