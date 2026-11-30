"""Explorer display order: experiments, observations and observation layers incl. digital plots."""

from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.models.function import FunctionModel
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run

from app.capabilities.context import AgentDependencies
from app.capabilities.ordering import ordering_tools
from app.services.presentation import arrange_raster_layers


def add_dataset(ws, observation_id, name, kind="raster", order=0):
    return ws.add("dataset", {"name": name, "kind": kind, "path_rel": f"rasters/{name}.tif",
                              "style": {"order": order}, "meta": {"count": 3}}, observation_id)


def add_observation(client, experiment_id, code, observed_at):
    sensor = client.get("/api/v1/sensors").json()[0]
    response = client.post("/api/v1/observations", json={
        "experiment_id": experiment_id, "code": code, "name": f"观测 {code}",
        "observed_at": observed_at, "sensor_profile_id": sensor["id"],
    })
    assert response.status_code == 200, response.text
    return response.json()


def ids(items):
    return [item["id"] for item in items]


def test_experiment_order_persists_without_bumping_revisions(client, observation):
    first = observation["experiment"]
    second = client.post("/api/v1/experiments", json={"code": "RGT02", "name": "第二试验"}).json()
    third = client.post("/api/v1/experiments", json={"code": "RGT03", "name": "第三试验"}).json()
    assert ids(client.get("/api/v1/experiments").json()) == [first["id"], second["id"], third["id"]]
    order = [third["id"], first["id"], second["id"]]
    response = client.post("/api/v1/experiments:arrange", json={"experiment_ids": order})
    assert response.status_code == 200, response.text
    assert ids(response.json()) == order
    listed = client.get("/api/v1/experiments").json()
    assert ids(listed) == order
    # Display order never invalidates metadata drafts guarded by updated_at.
    assert {item["id"]: item["updated_at"] for item in listed}[first["id"]] == first["updated_at"]
    assert client.put(f"/api/v1/experiments/{first['id']}", headers={"If-Match": first["updated_at"]},
                      json={"code": "RGT01", "name": "改名试验"}).status_code == 200
    assert ids(client.get("/api/v1/experiments").json()) == order
    # A new experiment is appended after the arranged ones.
    fourth = client.post("/api/v1/experiments", json={"code": "RGT04", "name": "第四试验"}).json()
    assert ids(client.get("/api/v1/experiments").json()) == [*order, fourth["id"]]
    for invalid in ([third["id"], first["id"]], [*order, fourth["id"], fourth["id"]]):
        rejected = client.post("/api/v1/experiments:arrange", json={"experiment_ids": invalid})
        assert rejected.status_code == 409
    restored = client.post("/api/v1/experiments:arrange", json={"experiment_ids": None}).json()
    assert ids(restored) == [first["id"], second["id"], third["id"], fourth["id"]]
    events = client.app.state.events.after(0)
    assert any(item["event"] == "domain.changed" and item["data"].get("operation") == "hierarchy.changed"
               and item["data"].get("kind") == "experiment" for item in events)


def test_observation_order_defaults_to_date_and_stays_within_experiment(client, observation):
    experiment_id = observation["experiment"]["id"]
    early = add_observation(client, experiment_id, "R00", "2026-10-01T00:00:00Z")
    late = add_observation(client, experiment_id, "R09", "2026-12-01T00:00:00Z")
    base = observation["observation"]
    query = {"experiment_id": experiment_id}
    assert ids(client.get("/api/v1/observations", params=query).json()) == [early["id"], base["id"], late["id"]]
    order = [late["id"], early["id"], base["id"]]
    saved = client.post("/api/v1/observations:arrange",
                        json={"experiment_id": experiment_id, "observation_ids": order})
    assert saved.status_code == 200, saved.text
    assert ids(saved.json()) == order
    assert ids(client.get("/api/v1/observations", params=query).json()) == order
    assert client.app.state.workspace.get("observation", base["id"])["updated_at"] == base["updated_at"]
    other = client.post("/api/v1/experiments", json={"code": "RGT02", "name": "第二试验"}).json()
    moved = add_observation(client, other["id"], "R01", "2026-01-01T00:00:00Z")
    rejected = client.post("/api/v1/observations:arrange", json={
        "experiment_id": experiment_id, "observation_ids": [*order, moved["id"]]})
    assert rejected.status_code == 409
    # Unfiltered listings follow experiment order, then each experiment's display order.
    client.post("/api/v1/experiments:arrange", json={"experiment_ids": [other["id"], experiment_id]})
    assert ids(client.get("/api/v1/observations").json()) == [moved["id"], *order]
    restored = client.post("/api/v1/observations:arrange",
                           json={"experiment_id": experiment_id, "observation_ids": None})
    assert ids(restored.json()) == [early["id"], base["id"], late["id"]]


def test_layer_order_places_plot_layer_between_rasters(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    rgb = add_dataset(ws, obs, "RGB", order=2)
    dsm = add_dataset(ws, obs, "DSM", order=1)
    table = add_dataset(ws, obs, "实测表", kind="table", order=0)
    add_dataset(ws, obs, "裁片", kind="plot_crop", order=5)
    url = f"/api/v1/observations/{obs}/layers"
    assert ids(client.get(url).json()) == ["plots", rgb["id"], dsm["id"], table["id"]]
    order = [rgb["id"], "plots", table["id"], dsm["id"]]
    response = client.post(url + ":arrange", json={"layer_ids": order})
    assert response.status_code == 200, response.text
    assert ids(response.json()) == order
    assert ids(client.get(url).json()) == order
    saved_observation = ws.get("observation", obs)
    assert saved_observation["data"]["plot_layer_order"] == 3
    assert saved_observation["updated_at"] == observation["observation"]["updated_at"]
    assert ws.get("dataset", rgb["id"])["data"]["style"]["order"] == 4
    assert ws.get("dataset", dsm["id"])["data"]["style"]["order"] == 1
    # Missing the plot layer or a dataset is rejected without partial writes.
    for invalid in ([rgb["id"], table["id"], dsm["id"]], [*order, "plots"]):
        assert client.post(url + ":arrange", json={"layer_ids": invalid}).status_code == 409
    assert ids(client.get(url).json()) == order
    events = [item for item in client.app.state.events.after(0)
              if item["event"] == "domain.changed" and item["data"].get("operation") == "layer.order"]
    assert events and events[-1]["data"]["observation_id"] == obs
    # The raster-only Agent tool refills raster slots and keeps plots and tables in place.
    arrange_raster_layers(ws, obs, [dsm["id"], rgb["id"]])
    assert ids(client.get(url).json()) == [dsm["id"], "plots", table["id"], rgb["id"]]


def test_display_order_tools_follow_read_only_policy(client, observation):
    ws = client.app.state.workspace
    experiment_id = observation["experiment"]["id"]
    obs = observation["observation"]["id"]
    rgb = add_dataset(ws, obs, "RGB", order=1)
    second = add_observation(client, experiment_id, "R02", "2026-12-01T00:00:00Z")
    ctx = SimpleNamespace(deps=AgentDependencies(ws, "test", obs, lambda: None), run_id="test")
    assert set(ordering_tools(read_only=True).tools) == {"read_display_order"}
    tools = ordering_tools().tools
    current = tools["read_display_order"].function(ctx, observation_id=obs)
    assert current.experiment_id == experiment_id
    assert [item.id for item in current.observations] == [obs, second["id"]]
    assert [item.id for item in current.layers] == ["plots", rgb["id"]]
    reordered = tools["arrange_observations_order"].function(ctx, experiment_id, [second["id"], obs])
    assert [item.id for item in reordered] == [second["id"], obs]
    layers = tools["arrange_observation_layers"].function(ctx, obs, [rgb["id"], "plots"])
    assert [item.id for item in layers] == [rgb["id"], "plots"]
    with pytest.raises(ModelRetry, match="plots"):
        tools["arrange_observation_layers"].function(ctx, obs, [rgb["id"]])
    with pytest.raises(ModelRetry, match="全部试验"):
        tools["arrange_experiments_order"].function(ctx, [])


def test_agent_loads_display_order_capability(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    rgb = add_dataset(ws, obs, "RGB", order=1)
    configure(client)
    stage = 0

    async def stream(_messages, info):
        nonlocal stage
        stage += 1
        names = {item.name for item in info.function_tools}
        if stage == 1:
            yield tool("load_capability", {"id": "display_order"}, "load-order")
        elif stage == 2:
            assert {"read_display_order", "arrange_observation_layers"} <= names
            yield tool("arrange_observation_layers",
                       {"observation_id": obs, "layer_ids": [rgb["id"], "plots"]}, "arrange")
        else:
            yield "已把数字小区放到影像下方"

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client, prompt="把数字小区放到影像下面", observation_id=obs)["id"])
    assert run["status"] == "completed", run
    assert ids(client.get(f"/api/v1/observations/{obs}/layers").json()) == [rgb["id"], "plots"]
    published = [event["payload"] for event in runtime.repository.list_events(run["id"])
                 if event["type"] == "domain.changed"]
    assert any(item.get("operation") == "layer.order" for item in published)
