"""Plot counts use saved rows, not page length, draft features or raster crops."""

import json
from types import SimpleNamespace

from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_plots import save_payload

from app.capabilities.context import AgentDependencies, context_tools
from app.services.observations import observation_summary


def test_saved_counts_match_classic_and_ignore_drafts_crops_and_pagination(client, observation):
    ws = client.app.state.workspace
    identifier = observation["observation"]["id"]
    saved = client.post("/api/v1/plots:batch", json=save_payload(client, observation)).json()
    client.put("/api/v1/drafts/" + identifier, json={"collection": saved | {"features": []}})
    ws.add("dataset", {"name": "裁片", "kind": "plot_crop", "meta": {"count": 999}}, identifier)
    for i in range(51):
        client.post(
            "/api/v1/observations",
            json={
                "experiment_id": observation["experiment"]["id"],
                "code": f"R{i + 2:03}",
                "name": str(i),
                "observed_at": "2026-11-16T00:00:00Z",
                "sensor_profile_id": observation["sensor"]["id"],
            },
        ).raise_for_status()
    context = SimpleNamespace(deps=AgentDependencies(ws, "test", identifier, lambda: None))
    read = context_tools().tools["read_workspace_context"].function
    first, later = read(context), read(context, offset=50)
    assert first.saved_plot_count == later.saved_plot_count == 6
    assert first.observation_plot_count == later.observation_plot_count == 6
    assert first.observation_count == 52 and first.next_offset == 50 and later.next_offset is None
    assert len(later.observations) == 2
    summary = observation_summary(ws, identifier)
    stats = client.get("/api/v1/observation-stats").json()
    assert (
        summary.plot_count
        == next(x["plots"] for x in stats if x["observation_id"] == identifier)
        == 6
    )
    empty_id = next(x.id for x in first.observations if x.id != identifier)
    assert observation_summary(ws, empty_id).plot_count == 0
    context.deps.observation_id = None
    assert read(context).observation_plot_count is None


def test_normal_harness_answers_count_with_one_domain_read(client, observation):
    configure(client)
    client.post("/api/v1/plots:batch", json=save_payload(client, observation)).raise_for_status()

    async def stream(messages, _info):
        values = [
            part.content
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == "read_workspace_context"
        ]
        if not values:
            yield tool("read_workspace_context", {}, "count")
        else:
            assert values[-1].observation_plot_count == 6
            yield f"当前观测已保存 {values[-1].observation_plot_count} 个数字小区"

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(
        client,
        start(
            client, "当前一共有多少个数字小区？", observation_id=observation["observation"]["id"]
        )["id"],
    )
    assert run["status"] == "completed", json.dumps(run)
    assert run["usage"]["requests"] == 2 and run["usage"]["tool_calls"] == 1
    assert not runtime.jobs.list()
