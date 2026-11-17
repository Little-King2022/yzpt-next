"""Shared hierarchy invalidation and Agent-produced, durable Classic navigation buttons."""
import json
from datetime import date

from pydantic_ai.models.function import DeltaToolCall
from sqlalchemy import select
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import agui_events, install_model, tool_results

from app.db import RunEvent
from app.schemas import ExperimentInput
from app.services.importing import ensure_experiment, ensure_observation


def test_import_metadata_publishes_durable_hierarchy_invalidations(client, observation):
    ws = client.app.state.workspace
    body = ExperimentInput(name="2025邓州玉米试验", crop="玉米")
    experiment = ensure_experiment(ws, body)
    sensor = observation["sensor"]["id"]
    obs = ensure_observation(ws, experiment["id"], date(2025, 6, 10), sensor)
    with ws.session() as session:
        events = [row.data for row in session.scalars(select(RunEvent))
                  if row.data.get("payload", {}).get("id") in {experiment["id"], obs["id"]}]
    assert [e["payload"]["kind"] for e in events] == ["experiment", "observation"]
    assert all(e["payload"]["operation"] == "hierarchy.changed" for e in events)
    assert all(e["workspace_id"] == ws.binding()["workspace_id"] for e in events)
    assert ensure_experiment(ws, body)["id"] == experiment["id"]
    assert ensure_observation(ws, experiment["id"], date(2025, 6, 10), sensor)["id"] == obs["id"]
    assert experiment["id"] in {r["id"] for r in client.get("/api/v1/experiments").json()}
    assert obs["id"] in {r["id"] for r in client.get("/api/v1/observations").json()}


def test_harness_generates_validated_classic_buttons_without_followup_runs(client, observation):
    configure(client)
    calls = [
        {"page": "map", "observation_id": "missing"},
        {"page": "table", "observation_id": observation["observation"]["id"]},
        {"page": "overview", "experiment_id": observation["experiment"]["id"]},
        {"page": "map", "observation_id": observation["observation"]["id"]},
    ]
    results = []

    async def script(messages, _info):
        nonlocal results
        results = [r for r in tool_results(messages) if r.tool_name == "show_classic_page"]
        index = len(results)
        if index < len(calls):
            yield {0: DeltaToolCall(name="show_classic_page", json_args=json.dumps(calls[index]),
                                    tool_call_id=f"classic-{index}")}
        else:
            yield "已提供入口"

    install_model(client, script)
    run = wait_run(client, client.post("/api/v1/agent/runs", json={
        "request_id": "classic-links", "prompt": "提供 Classic 入口"}).json()["id"])
    assert run["status"] == "completed", run
    assert all(result.content.get("error") for result in results[:2])
    surfaces = client.get(f"/api/v1/agent/runs/{run['id']}/surfaces").json()
    assert len(surfaces) == 2
    for surface in surfaces:
        assert surface["actions"] == []
        root = surface["components"]["root"]
        assert root["component"] == "ClassicLink"
        assert root["experimentId"] == observation["experiment"]["id"]
        assert root["workspaceId"] == client.app.state.workspace.list("project")[0]["id"]
    events, _ = agui_events(client, run["id"])
    assert len([e for e in events if e.get("activityType") == "a2ui"]) == 2
    assert len(client.get("/api/v1/agent/runs").json()) == 1
