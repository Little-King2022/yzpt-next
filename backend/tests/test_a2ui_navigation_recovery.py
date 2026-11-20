"""Reproduce the wrapper/envelope mistakes observed in a real navigation run."""
import json
from types import SimpleNamespace

import pytest
from pydantic_ai.models.function import DeltaToolCall
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import install_model, tool_results

from app.agent.a2ui import MAX_SURFACES, RenderUiRequest, SurfaceView, a2ui_tools, apply_messages
from app.agent.classic_navigation import select_classic_targets


@pytest.mark.parametrize("wrapped", [True, False])
def test_normalizes_navigation_arrays_and_kind_envelopes_without_changing_data(wrapped):
    wrap = (lambda value: {"item": {"item": value}}) if wrapped else (lambda value: value)
    components = [
        {"id": "root", "component": "Column", "children": wrap(["tabs"])},
        {"id": "tabs", "component": "Tabs", "tabs": wrap([{"title": "试验", "child": "link"}])},
        {"id": "link", "component": "ClassicLink", "page": "overview", "experimentId": "actual-id"},
    ]
    data = {"item": {"item": ["user data stays wrapped"]}}
    surface = apply_messages({}, [{"kind": "createSurface", "surfaceId": "navigation",
        "components": wrap(components), "dataModel": data}], run_id="r", conversation_id="c")[0]
    assert surface.components["root"]["children"] == ["tabs"]
    assert surface.components["tabs"]["tabs"] == [{"title": "试验", "child": "link"}]
    assert surface.data_model == data


def test_preserves_component_named_item_and_template_children():
    surface = apply_messages({}, {"createSurface": {"surfaceId": "s", "components": {
        "root": {"component": "Column", "children": {"path": "/rows", "componentId": "item"}},
        "item": {"component": "Text", "text": {"@path": "label"}},
    }}}, run_id="r", conversation_id="c")[0]
    assert surface.components["item"]["id"] == "item"
    assert surface.components["root"]["children"]["componentId"] == "item"


def test_rejects_unknown_components_and_duplicate_ids_atomically():
    surfaces = {}
    with pytest.raises(ValueError, match="not in the catalog"):
        apply_messages(surfaces, {"kind": "createSurface", "surfaceId": "s", "components": {
            "item": [{"id": "root", "component": "JavaScript", "source": "alert(1)"}]}},
            run_id="r", conversation_id="c")
    assert surfaces == {}
    with pytest.raises(ValueError, match="duplicate component IDs"):
        apply_messages(surfaces, {"createSurface": {"surfaceId": "s", "components": [
            {"id": "root", "component": "Text", "text": "a"},
            {"id": "root", "component": "Text", "text": "b"}]}}, run_id="r", conversation_id="c")
    assert surfaces == {}


def test_surface_replacement_at_limit_preserves_monotonic_version():
    surfaces = {f"s{i}": SurfaceView(surface_id=f"s{i}", run_id="r", conversation_id="c",
        catalog_id="yzpt://a2ui/catalog/v1", components={}, updated_at="now", version=3)
        for i in range(MAX_SURFACES)}
    replacement = {"createSurface": {"surfaceId": "s0", "components": [
        {"id": "root", "component": "Text", "text": "replacement"}]}}
    result = apply_messages(surfaces, [{"deleteSurface": {"surfaceId": "s0"}}, replacement],
                            run_id="r", conversation_id="c")
    assert result[0].version == 5 and len(surfaces) == MAX_SURFACES


def test_recovery_reports_actual_fields_example_and_repeated_error_without_publishing():
    saved, published = [], []
    store = SimpleNamespace(load=lambda _: {}, save=lambda *args: saved.append(args))
    ctx = SimpleNamespace(deps=SimpleNamespace(check_binding=lambda: None, run_id="r", conversation_id="c"))
    render = a2ui_tools(store, lambda *args: published.append(args)).tools["render_ui"].function
    bad = RenderUiRequest(messages={"createSurface": {"surfaceId": "s", "components": [], "surprise": 1}})
    first, second = render(ctx, bad), render(ctx, bad)
    assert first["status"] == "invalid" and second["same_error_count"] == 2
    assert "surprise" in first["error"]
    assert first["recovery"]["example"]["createSurface"]["components"][0]["id"] == "root"
    assert "show_classic_pages" in first["recovery"]["navigation"]
    assert saved == published == []


def test_navigation_inventory_returns_only_bounded_table_targets_without_dataset_details(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    ws.add("dataset", {"name": "影像", "kind": "raster", "meta": {"large": "not returned"}}, obs)
    for index in range(51):
        ws.add("dataset", {"name": f"表格{index}", "kind": "table", "path_rel": "private.csv"}, obs)
    ctx = SimpleNamespace(deps=SimpleNamespace(check_binding=lambda: None, workspace=ws))
    listing = a2ui_tools(None, None).tools["list_classic_pages"].function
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
    links = [node for node in surfaces[0]["components"].values() if node["component"] == "ClassicLink"]
    assert len(links) == 3
    assert {node["observationId"] for node in links if node["page"] == "map"} == {observation["observation"]["id"]}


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
    assert len(surfaces) == 1 and surfaces[0]["version"] == 3
    assert len(surfaces[0]["components"]) == 5
    tasks = client.get(f"/api/v1/agent/runs/{run['id']}/tasks").json()
    assert tasks[0]["status"] == "failed" and tasks[1]["status"] == "succeeded"
    entries = client.get("/api/v1/agent/library").json()["entries"]
    assert {"show_classic_page", "show_classic_pages", "render_ui"} <= {row["name"] for row in entries}
