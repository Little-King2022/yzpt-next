"""Import supervision regressions use bounded synthetic files in temporary workspaces."""
import json
from datetime import date
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from conftest import wait_job
from pydantic_ai import ModelRetry
from pydantic_ai.models.function import FunctionModel
from rasterio.transform import from_origin
from shapely.geometry import box
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run

from app.capabilities.context import AgentDependencies
from app.capabilities.importing import import_tools
from app.core import UserError
from app.plots import Plots
from app.schemas import ExperimentInput
from app.services.import_inspection import audit_import_observation
from app.services.importing import ensure_experiment, ensure_observation


def test_daily_observations_reuse_and_reject_ambiguity(client, observation):
    ws = client.app.state.workspace
    exp = observation["experiment"]
    sensor = observation["sensor"]["id"]
    body = ExperimentInput.model_validate(ws.get("experiment", exp["id"])["data"])
    assert ensure_experiment(ws, body)["id"] == exp["id"]
    first = ensure_observation(ws, exp["id"], date(2025, 3, 20), sensor)
    assert ensure_observation(ws, exp["id"], date(2025, 3, 20), sensor)["id"] == first["id"]
    second = ensure_observation(ws, exp["id"], date(2025, 4, 2), sensor)
    assert second["id"] != first["id"]
    duplicate = first["data"] | {"code": "DUP", "name": "duplicate"}
    ws.add("observation", duplicate, exp["id"])
    with pytest.raises(UserError, match="当天已有多次观测"):
        ensure_observation(ws, exp["id"], date(2025, 3, 20), sensor)


def test_harness_import_jobs_preserve_roles_and_deduplicate(client, observation, tmp_path):
    configure(client)
    path = tmp_path / "中文 DSM.tif"
    with rasterio.open(path, "w", driver="GTiff", count=1, width=64, height=64,
                       dtype="float32", crs="EPSG:32650", nodata=-9999,
                       transform=from_origin(500000, 3300000, .1, .1)) as dst:
        dst.write(np.full((1, 64, 64), 12.5, dtype=np.float32))
    original = path.read_bytes()
    calls = [
        ("load_capability", {"id": "data_import"}),
        ("read_import_context", {}),
        ("submit_data_import", {"path": str(path), "observation_id": observation["observation"]["id"],
                                "data_role": "dsm", "source_group": "2025-03-20"}),
        ("submit_data_import", {"path": str(path), "observation_id": observation["observation"]["id"],
                                "data_role": "dsm", "source_group": "2025-03-20"}),
    ]
    stage = 0

    async def stream(messages, info):
        nonlocal stage
        if stage < len(calls):
            name, args = calls[stage]
            stage += 1
            yield tool(name, args, "import-" + str(stage))
        else:
            yield "已提交真实导入"

    client.app.state.agent_runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client)["id"], timeout=30)
    assert run["status"] == "completed", run
    jobs = client.app.state.jobs.list()
    assert len(jobs) == 1
    job = wait_job(client, jobs[0]["id"])
    assert job["state"] == "succeeded", job
    assert job["owner_run_id"] == run["id"] and job["result"]["artifact_ids"]
    dataset = client.app.state.workspace.list("dataset")[0]
    assert dataset["data"]["meta"]["data_role"] == "dsm"
    assert dataset["data"]["meta"]["bands"][0]["role"] == "dsm"
    assert dataset["data"]["meta"]["source_group"] == "2025-03-20"
    with rasterio.open(client.app.state.workspace.require() / dataset["data"]["path_rel"]) as src:
        assert src.read(1)[0, 0] == 12.5 and src.nodata == -9999
    workspace = client.app.state.workspace
    workspace.update("dataset", dataset["id"], {"path_rel": dataset["data"]["path_rel"].replace("/", "\\")})
    assert audit_import_observation(workspace, Plots(workspace), observation["observation"]["id"])[
        "missing_dataset_ids"
    ] == []
    assert path.read_bytes() == original


def test_vector_source_and_plot_save_are_idempotent_and_preserve_drafts(client, observation, tmp_path):
    source = tmp_path / "中文 小区.shp"
    gpd.GeoDataFrame({"source_id": [41, 42]}, geometry=[box(500000, 3300000, 500002, 3300002),
        box(500003, 3300000, 500005, 3300002)], crs="EPSG:32650").to_file(source)
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    # Real durable Job/publication; no LLM is needed to test acceptance safeguards.
    job = client.app.state.jobs.submit("vector_import", "测试导入", {
        "path": str(source), "observation_id": obs, "retain_source": True})
    job = wait_job(client, job["id"])
    assert job["state"] == "succeeded", job
    vector = ws.list("dataset")[0]["data"]
    assert vector["kind"] == "vector" and vector["meta"]["feature_count"] == 2
    assert {p.rsplit(".", 1)[1] for p in vector["meta"]["files"]} >= {"shp", "shx", "dbf", "prj"}
    assert all((ws.require() / p).exists() for p in vector["meta"]["files"])
    deps = AgentDependencies(ws, "test-import", None, lambda: None, plots=Plots(ws))
    ctx = SimpleNamespace(deps=deps, run_id="test-import")
    save = import_tools().tools["save_imported_plot_mask"].function
    ws.add("draft", {"collection": {}}, obs)
    with pytest.raises(ModelRetry, match="不能覆盖"):
        save(ctx, job["id"], "真实源田块")
    # Remove only a temporary test fixture, never production data.
    ws.delete("draft", ws.list("draft", obs)[0]["id"])
    saved = save(ctx, job["id"], "真实源田块")
    assert saved["plot_count"] == 2
    assert save(ctx, job["id"], "真实源田块")["already_saved"]
    plots = deps.plots.collection(obs)["features"]
    assert {p["properties"]["source_id"] for p in plots} == {41, 42}
    assert len({p["properties"]["plot_code"] for p in plots}) == 2
    assert ws.get("observation", obs)["data"]["plot_revision"] == 1
    assert json.loads(json.dumps(plots))
