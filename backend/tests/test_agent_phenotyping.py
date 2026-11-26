"""Controlled model integration checks exercise real shared Jobs and saved artifacts."""

import json

import pytest
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import agui_events, install_model, validate_agui
from test_phenotyping import measurement_source as measurement_source

from app.capabilities.phenotyping import analysis_tools, phenotyping_tools
from app.phenotyping.schemas import MeasurementRequest
from app.schemas import JobView


def test_wrong_analysis_record_type_does_not_abort_parallel_tool_calls(client, observation):
    configure(client)
    runtime = client.app.state.agent_runtime
    experiment_id = observation["experiment"]["id"]
    result_set = runtime.ws.add("phenotype_result_set", {"name": "结果集"}, experiment_id)
    analysis = runtime.ws.add("analysis", {"result": {"n": 1}}, experiment_id)
    calls = []

    async def stream(messages, _info):
        results = {part.tool_call_id: part for message in messages for part in message.parts
                   if isinstance(part, ToolReturnPart)}
        calls.append(results)
        if len(calls) == 1:
            yield tool("load_capability", {"id": "phenotype_analysis"}, "load")
        elif len(calls) == 2:
            yield {index: DeltaToolCall(name="read_phenotype_analysis", tool_call_id=label,
                                        json_args=json.dumps({"analysis_id": record["id"]}))
                   for index, (label, record) in enumerate((("analysis", analysis), ("result-set", result_set)))}
        else:
            yield "已读取有效分析和错误详情"

    install_model(client, stream)
    run = wait_run(client, start(client, observation_id=observation["observation"]["id"])["id"])
    assert run["status"] == "completed", run
    assert len(calls) == 3
    assert calls[-1]["analysis"].content["result"]["n"] == 1
    assert calls[-1]["result-set"].outcome == "failed"
    error = json.loads(calls[-1]["result-set"].content)
    assert error["code"] == "not_found" and "result_set_id" in error["error"]
    events, _ = agui_events(client, run["id"])
    validate_agui(events)
    assert not any(event["type"] == "RUN_ERROR" for event in events)
    failure = next(event for event in events if event["type"] == "TOOL_CALL_RESULT"
                   and event["toolCallId"] == "result-set")
    assert json.loads(failure["content"]) == error
    assert any(item["type"] == "tool.failed" for item in runtime.repository.list_events(run["id"]))


@pytest.fixture
def saved_measurement_source(client, observation, measurement_source):
    workspace, dataset, _plots, _request, _path = measurement_source
    from test_phenotyping import feature

    item = feature()
    item.pop("id")
    response = client.post("/api/v1/plots:batch", json={
        "type": "FeatureCollection", "observation_id": observation["observation"]["id"],
        "field_id": observation["field"]["id"], "crs": "EPSG:32650", "revision": 0,
        "features": [item],
    })
    assert response.status_code == 200, response.text
    return workspace, dataset


def test_harness_progressive_skills_measurement_analysis_report_jobs(
    client, observation, saved_measurement_source,
):
    configure(client)
    workspace, dataset = saved_measurement_source
    oid = observation["observation"]["id"]
    request = MeasurementRequest(observation_id=oid, dataset_id=dataset["id"]).model_dump()
    stage = 0
    known = {}
    available = []
    results = {}

    async def stream(messages, info):
        nonlocal stage
        available.append({item.name for item in info.function_tools})
        for message in messages:
            for part in message.parts:
                if isinstance(part, ToolReturnPart):
                    results[part.tool_call_id] = part
        if "measurement" in results:
            known["measurement"] = JobView.model_validate(results["measurement"].content).id
        if "analysis" in results:
            known["analysis"] = JobView.model_validate(results["analysis"].content).id
        if "analysis-wait" in results:
            known["analysis_id"] = results["analysis-wait"].content["jobs"][0]["references"]["analysis_id"]
        if "report" in results:
            known["report"] = JobView.model_validate(results["report"].content).id
        calls = [
            ("load_capability", {"id": "phenotype-measurement"}, "measurement-skill"),
            ("load_capability", {"id": "phenotyping"}, "measurement-tools"),
            ("submit_phenotype_measurement", {"request": request}, "measurement"),
            ("load_capability", {"id": "domain_compute"}, "job-tools"),
            ("await_jobs", {"job_ids": [known.get("measurement", "")]}, "measurement-wait"),
            ("read_measurements", {"observation_id": oid}, "measurements"),
            ("save_phenotype_recipe", {"job_id": known.get("measurement", ""), "name": "RGB覆盖度方法"}, "recipe"),
            ("load_capability", {"id": "phenotype-analysis"}, "analysis-skill"),
            ("load_capability", {"id": "phenotype_analysis"}, "analysis-tools"),
            ("submit_phenotype_analysis", {"request": {
                "kind": "screen", "observation_ids": [oid],
                "filters": [{"trait": "coverage", "minimum": 90}],
            }}, "analysis"),
            ("await_jobs", {"job_ids": [known.get("analysis", "")]}, "analysis-wait"),
            ("read_job", {"job_id": known.get("analysis", "")}, "analysis-read"),
            ("submit_phenotype_report", {"request": {
                "analysis_ids": [known.get("analysis_id", "")], "title": "Agent真实表型报告",
            }}, "report"),
            ("await_jobs", {"job_ids": [known.get("report", "")]}, "report-wait"),
        ]
        if stage < len(calls):
            name, args, identifier = calls[stage]
            stage += 1
            yield tool(name, args, identifier)
        else:
            yield "已核对测量、筛选与报告成果"

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _config: FunctionModel(stream_function=stream)
    original_id = start(client, observation_id=oid)["id"]
    run = wait_run(client, original_id, timeout=60, follow_jobs=True)
    assert run["status"] == "completed", run
    assert "submit_phenotype_measurement" not in available[0]
    assert any("submit_phenotype_measurement" in names for names in available[2:])
    assert all(part.outcome == "success" for part in results.values()), results
    for identifier in ("measurement", "analysis", "analysis-read", "report"):
        returned = JobView.model_validate(results[identifier].content)
        assert not any(key.startswith("_") for key in returned.params)
    returned = JobView.model_validate(results["analysis-read"].content)
    assert returned.params["request"]["kind"] == "screen"
    assert returned.params["snapshot_sha256"]
    assert returned.result.analysis_id == known["analysis_id"]
    assert returned.result.artifact_ids
    assert results["measurement-wait"].content["jobs"][0]["references"]["measurement_ids"]
    assert results["report-wait"].content["jobs"][0]["references"]["report_id"]
    rows = client.get("/api/v1/phenotyping/measurements", params={"observation_id": oid}).json()
    assert next(row for row in rows if row["trait"] == "coverage")["value"] == 100
    assert next(row for row in rows if row["trait"] == "exg")["value"] == pytest.approx(0.8)
    analysis = client.get(f"/api/v1/analysis/{known['analysis_id']}").json()
    assert analysis["result"]["n"] == 1
    assert analysis["measurement_job_ids"] == [known["measurement"]]
    assert len(client.get("/api/v1/phenotyping/recipes").json()) == 1
    report_job = workspace.get("job", known["report"])["data"]
    assert report_job["state"] == "succeeded", report_job
    assert any((workspace.require() / name).is_file() for name in report_job["result"]["files"] if name.endswith(".docx"))
    owners = {record["id"] for record in runtime.repository.list_runs() if record["root_run_id"] == original_id}
    assert {job["owner_run_id"] for job in runtime.jobs.list()} <= owners
    assert all(job["result"]["artifact_ids"] for job in runtime.jobs.list())


def test_read_only_science_tools_and_real_library_metadata(client):
    assert set(phenotyping_tools(read_only=True).tools) == {
        "read_phenotype_algorithms", "read_measurements", "read_phenotype_recipes",
        "preflight_phenotype_batch", "read_phenotype_batch",
    }
    assert set(analysis_tools(read_only=True).tools) == {
        "read_phenotype_analysis", "preflight_phenotype_analysis", "read_trial_workflow",
        "read_phenotype_result_set", "read_trial_selection", "preview_trial_layout", "preview_trial_table",
    }
    entries = client.get("/api/v1/agent/library").json()
    if isinstance(entries, dict):
        entries = entries.get("entries", [])
    names = {entry["name"] for entry in entries}
    assert {"phenotype-measurement", "phenotype-analysis", "submit_phenotype_measurement",
            "submit_phenotype_analysis", "submit_phenotype_report"} <= names


def test_mcp_science_discovery_has_typed_contract_without_creating_jobs(client):
    headers = {"Accept": "application/json, text/event-stream", "Host": "127.0.0.1:8000"}
    listed = client.post("/api/v1/mcp/", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
    })
    assert listed.status_code == 200, listed.text
    tools = {item["name"]: item for item in listed.json()["result"]["tools"]}
    assert {"submit_phenotype_measurement", "read_measurements", "submit_phenotype_analysis",
            "read_phenotype_analysis", "submit_phenotype_report", "preflight_phenotype_batch",
            "submit_phenotype_batch", "save_trial_selection"} <= tools.keys()
    schema = tools["submit_phenotype_measurement"]["inputSchema"]
    assert "request" in schema["properties"] and "binding" in schema["properties"]
    response = client.post("/api/v1/mcp/", headers=headers, json={
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "discover_capabilities", "arguments": {}},
    })
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    content = json.dumps(result, ensure_ascii=False)
    assert "phenotyping" in content and "phenotype_analysis" in content
    assert not client.app.state.jobs.list()
