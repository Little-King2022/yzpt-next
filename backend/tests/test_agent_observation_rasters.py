from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.models.function import FunctionModel
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run

from app.capabilities.context import AgentDependencies
from app.capabilities.observation_rasters import observation_raster_tools
from app.services.presentation import RasterRenameRequest


def add_raster(ws, observation_id, role=None):
    return ws.add("dataset", {
        "name": "同名影像", "kind": "raster", "path_rel": "rasters/source.tif",
        "style": {"order": 3}, "meta": {"data_role": role, "count": 1},
    }, observation_id)


def rename_args(raster, name):
    return {"observation_id": raster["parent_id"], "dataset_id": raster["id"],
            "expected_revision": raster["updated_at"], "name": name}


@pytest.mark.parametrize("read_only", [False, True])
def test_harness_exposes_raster_tools_by_policy(client, observation, read_only):
    ws = client.app.state.workspace
    experiment_id = observation["experiment"]["id"]
    first = observation["observation"]
    second = ws.add("observation", first["data"] | {"code": "R02", "name": "另一期"}, experiment_id)
    rgb = add_raster(ws, first["id"], "rgb")
    dsm = add_raster(ws, second["id"], "dsm")
    unknown = add_raster(ws, first["id"])
    configure(client)
    ws.settings.write({"agent_read_only": read_only})
    stage = 0

    async def stream(_messages, info):
        nonlocal stage
        stage += 1
        names = {item.name for item in info.function_tools}
        if stage == 1:
            yield tool("load_capability", {"id": "observation_rasters"}, "load-rasters")
        elif stage == 2:
            assert "list_observation_rasters" in names
            assert ("rename_observation_rasters" in names) == (not read_only)
            yield tool("list_observation_rasters", {}, "read-rasters")
        elif stage == 3 and not read_only:
            yield tool("rename_observation_rasters", {"request": {"changes": [
                rename_args(rgb, "同名影像 RGB"), rename_args(dsm, "同名影像 DSM"),
            ]}}, "rename-rasters")
        else:
            yield "处理完成"

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client, prompt="给本试验影像名称加上 RGB/DSM",
                                 observation_id=first["id"])["id"])
    assert run["status"] == "completed", run
    assert run["observation_id"] == first["id"]
    events = runtime.repository.list_events(run["id"])
    published = [event["payload"] for event in events if event["type"] == "domain.changed"]
    assert {event["observation_id"] for event in published} == (
        set() if read_only else {first["id"], second["id"]}
    )
    for record, suffix in [(rgb, " RGB"), (dsm, " DSM"), (unknown, "")]:
        saved = ws.get("dataset", record["id"])
        expected_name = record["name"] + ("" if read_only else suffix)
        assert saved["name"] == expected_name
        assert saved["data"] == record["data"] | {"name": expected_name}


def test_raster_roles_and_atomic_rename_reject_wrong_owner_and_stale_revision(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    a, b = add_raster(ws, obs, "dsm"), add_raster(ws, obs)
    tools = observation_raster_tools().tools
    ctx = SimpleNamespace(deps=AgentDependencies(ws, "test", obs, lambda: None), run_id="test")
    rows = tools["list_observation_rasters"].function(ctx, observation_id=obs).rasters
    assert {row.dataset_id: (row.role, row.revision) for row in rows} == {
        a["id"]: ("dsm", a["updated_at"]), b["id"]: ("", b["updated_at"]),
    }
    rename = tools["rename_observation_rasters"].function
    first = rename_args(a, "更名 DSM")
    second = rename_args(b, "另一个名称")
    for invalid, message in [
        (second | {"observation_id": "wrong-owner"}, "不属于指定观测"),
        (second | {"expected_revision": "stale"}, "整批未保存"),
    ]:
        with pytest.raises(ModelRetry, match=message):
            rename(ctx, RasterRenameRequest(changes=[first, invalid]))
        assert ws.get("dataset", a["id"]) == a
        assert ws.get("dataset", b["id"]) == b
    request = RasterRenameRequest(changes=[first, second])
    assert all(item.changed for item in rename(ctx, request))
    assert not any(item.changed for item in rename(ctx, request))
