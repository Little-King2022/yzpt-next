"""External MCP discovery, scope isolation and durable intent recovery."""

import asyncio

import pytest
from test_mcp_bridge import enable_server
from test_modelops import yolo_dataset
from test_phenotyping import measurement_source as measurement_source  # noqa: PLC0414 (pytest fixture re-export)
from test_plots import save_payload

from app.agent.mcp import create_mcp_server
from app.agent.mcp_server import professional_job_view
from app.phenotyping import run
from app.services.observations import bounded_metadata
from app.services.phenotyping import prepare_measurement, publish_measurements

ENDPOINT = "/api/v1/mcp/local/"
HEADERS = {"Host": "127.0.0.1:8000", "Authorization": "Bearer test-external-mcp", "Accept": "application/json, text/event-stream"}


@pytest.fixture
def professional(monkeypatch, request):
    monkeypatch.setenv("YZPT_MCP_BRIDGE_TOKEN", "test-external-mcp")
    client = request.getfixturevalue("client")
    enable_server(client)
    return client


def rpc(client, method, params):
    reply = client.post(ENDPOINT, headers=HEADERS, json={
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
    })
    assert reply.status_code == 200, reply.text
    return reply.json()


def call(client, name, **arguments):
    reply = rpc(client, "tools/call", {"name": name, "arguments": arguments})["result"]
    assert not reply.get("isError"), reply
    result = reply["structuredContent"]
    return result["result"] if set(result) == {"result"} else result


def test_cold_catalog_matches_protected_server(professional):
    client = professional
    local = asyncio.run(create_mcp_server(None, None, None, None, external=True).list_tools())
    listed = rpc(client, "tools/list", {})["result"]["tools"]
    assert {tool.name: tool.input_schema for tool in local} == {tool["name"]: tool["inputSchema"] for tool in listed}
    names = {tool["name"] for tool in listed}
    assert {"submit_native_job", "delete_cv_model", "set_default_model"}.isdisjoint(names)
    assert {item["capability_id"] for item in call(client, "discover_capabilities")} == names
    for tool in ("submit_native_job", "delete_cv_model"):
        denied = rpc(client, "tools/call", {"name": tool, "arguments": {}})
        assert "error" in denied or denied["result"]["isError"]

    for name, field in (("submit_cv_training", "split_id"), ("submit_cv_evaluation", "candidate_id"),
                        ("resume_cv_training", "training_run_id"), ("create_cv_split", "snapshot_id")):
        schema = next(tool["inputSchema"] for tool in listed if tool["name"] == name)
        definition = schema["properties"]["request"]["$ref"].split("/")[-1]
        assert field in schema["$defs"][definition]["required"]
    assert client.post(ENDPOINT).status_code == 401
    assert client.post("/api/v1/mcp/", headers=HEADERS).status_code == 401
    assert client.get("/api/v1/jobs", headers=HEADERS).status_code == 401


def test_standard_catalog_retains_existing_profiles():
    async def catalog():
        standard = create_mcp_server(None, None, None, None)
        return {tool.name: tool for tool in await standard.list_tools()}

    tools = asyncio.run(catalog())
    assert {"submit_native_job", "delete_cv_model"}.issubset(tools)
    assert {"read_experiments", "resume_cv_training", "read_job_by_operation_key"}.isdisjoint(tools)
    assert set(tools["read_workspace_context"].input_schema["properties"]) == {"offset"}
    assert tools["submit_cv_training"].input_schema["properties"]["request"]["type"] == "object"
    artifacts = tools["list_artifacts"].output_schema
    assert "local_path" not in artifacts["$defs"]["MCPArtifactRef"]["properties"]


def test_saved_plots_and_stale_binding(professional, observation):
    client = professional
    assert client.post("/api/v1/plots:batch", json=save_payload(client, observation)).is_success
    second = client.post("/api/v1/observations", json={
        "experiment_id": observation["experiment"]["id"], "code": "R02", "name": "拔节期",
        "observed_at": "2026-11-16T00:00:00Z", "sensor_profile_id": observation["sensor"]["id"],
    }).json()
    assert client.post("/api/v1/plots:apply", json={
        "source_observation_id": observation["observation"]["id"], "target_observation_id": second["id"],
    }).is_success
    binding = call(client, "read_workspace_binding")
    context = call(client, "read_workspace_context", binding=binding, offset=1)
    assert context["saved_plot_count"] == 12
    assert context["hierarchy"]["project_distinct_plot_code_count"] == 6
    assert [observation["plot_count"] for observation in context["observations"]] == [6]
    stale = rpc(client, "tools/call", {"name": "read_workspace_context",
                                       "arguments": {"binding": binding | {"workspace_epoch": "expired"}}})
    assert stale["result"]["isError"] and "workspace_changed" in str(stale)


def test_workshop_jobs_are_independent_and_recoverable(professional, tmp_path):
    client = professional
    folder = yolo_dataset(tmp_path / "已授权 麦穗")
    client.app.state.access.grant_source(str(folder))
    task = call(client, "create_modelling_task",
                request={"name": "检测麦穗", "task_type": "object_detection", "classes": ["麦穗"]})
    args = {"request": {"task_id": task["id"], "path": str(folder), "name": "测试数据"},
            "operation_key": "import-01"}
    accepted = call(client, "import_cv_dataset", **args)
    assert call(client, "import_cv_dataset", **args)["id"] == accepted["id"]
    conflict = rpc(client, "tools/call", {"name": "import_cv_dataset", "arguments": args | {
        "request": args["request"] | {"name": "其他数据"},
    }})["result"]
    assert conflict["isError"] and "operation_conflict" in str(conflict)
    assert call(client, "read_job_by_operation_key", scope="modelops", operation_key="import-01")["id"] == accepted["id"]
    assert call(client, "read_cv_job", job_id=accepted["id"])["id"] == accepted["id"]
    binding = call(client, "read_workspace_binding")
    assert call(client, "read_job_by_operation_key", scope="project", operation_key="import-01", binding=binding) is None
    assert rpc(client, "tools/call", {"name": "read_job", "arguments": {
        "job_id": accepted["id"], "binding": binding,
    }})["result"]["isError"]
    assert call(client, "cancel_cv_job", job_id=accepted["id"])["id"] == accepted["id"]

def test_band_metadata_projects_header_fields_only():
    band = {"index": 1, "name": "R" * 230, "role": "red", "center_nm": 650,
            "bandwidth_nm": 25, "pixels": [1, 2, 3], "nested": {"unknown": 0}}
    result = bounded_metadata({"bands": [band] * 40, "band_names": ["R", "G", "B"], "pixels": [[1]]})
    assert len(result["bands"]) == 32 and result["band_names"] == ["R", "G", "B"]
    assert result["bands"][0] == {"index": 1, "name": "R" * 200, "role": "red", "center_nm": 650, "bandwidth_nm": 25}
    assert "pixels" not in result


def test_field_measurement_page_withholds_sampling_geometry(professional, measurement_source):
    ws, _dataset, plots, request, _path = measurement_source
    params = prepare_measurement(ws, plots, request) | {"_job_id": "numeric-job"}
    output = run(ws.require(), params, lambda *_: None)
    with ws.session() as session:
        publish_measurements(ws, session, "numeric-job", {}, output)
    records = call(professional, "read_measurements", observation_id=request.observation_id,
                   binding=call(professional, "read_workspace_binding"), trait="exg", limit=1)
    assert records[0]["value"] is not None and records[0]["job_id"] == "numeric-job"
    assert {"sampling_geometry", "sampling_crs", "params", "plot_properties"}.isdisjoint(records[0])
    payload = {"id": "numeric-job", "type": "phenotyping", "params": params, "title": "测量", "state": "succeeded",
               "progress": 1, "message": "已完成", "created_at": "now", "result": output}
    view = professional_job_view(payload)
    assert view.params["algorithms"] == request.algorithms
    assert "_input" not in view.params and "measurements" not in view.result.model_dump()


def test_training_job_returns_recipe_and_candidate_without_worker_paths():
    recipe = {"epochs": 12, "imgsz": 640, "batch": 4, "family": "yolo", "model_size": "n",
              "device": "cuda:0", "seed": 7}
    job = {"id": "job1", "type": "cv", "title": "检测", "state": "succeeded", "progress": 1,
           "message": "已完成", "created_at": "now", "params": {
               "op": "train", "recipe": recipe | {"base_file": "/ignored/model.pt"}, "split_id": "split-1",
               "config_directory": "/private", "_job_id": "job1", "training_run_id": "run-1"},
           "result": {"candidate": {"id": "candidate-1", "weights_rel": "/private"}}}
    view = professional_job_view(job)
    assert view.params["recipe"] == recipe
    assert view.params["split_id"] == "split-1" and view.result.summary["candidate_id"] == "candidate-1"
    assert "/private" not in view.model_dump_json()
