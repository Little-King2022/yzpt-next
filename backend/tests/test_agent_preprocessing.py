import json
import time

import rasterio
from conftest import wait_job
from pydantic_ai.models.function import FunctionModel
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_preprocess import source as source


def test_accepted_preprocessing_survives_lost_tool_response_and_new_intent_can_repeat(
    client, observation, source, monkeypatch,
):
    from app.capabilities import compute

    configure(client)
    original = compute.submit_preprocessing
    accepted = []
    request = {"type": "preprocess", "params": {
        "tool": "resample", "observation_id": observation["observation"]["id"],
        "inputs": [{"dataset_id": source["id"]}], "resolution": 2,
    }}

    def lose_response(*args, **kwargs):
        job = original(*args, **kwargs)
        accepted.append(job["id"])
        raise ConnectionError("injected after accepted Job, before tool response")

    monkeypatch.setattr(compute, "submit_preprocessing", lose_response)

    def model_stream():
        called = False

        async def stream(_messages, info):
            nonlocal called
            if "submit_preprocess" not in {item.name for item in info.function_tools}:
                yield tool("load_capability", {"id": "domain_compute"}, "load")
            elif not called:
                called = True
                yield tool("submit_preprocess", {"request": request}, "resample")
            else:
                yield "已核对作业引用"
        return stream

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _config: FunctionModel(stream_function=model_stream())
    initial = wait_run(client, start(client, observation_id=observation["observation"]["id"])["id"])
    assert initial["status"] == "failed", initial
    assert len(accepted) == 1
    result = wait_job(client, accepted[0])
    assert result["state"] == "succeeded", result
    output_id = result["result"]["dataset_ids"][0]
    output = runtime.ws.get("dataset", output_id)
    with rasterio.open(runtime.ws.require() / output["data"]["path_rel"]) as raster:
        assert (raster.width, raster.height) == (512, 512)
    monkeypatch.setattr(compute, "submit_preprocessing", original)
    # Reopen the actual database and reconstruct runtime state from checkpoints and Jobs.
    root = runtime.ws.require()
    deadline = time.monotonic() + 3
    while runtime.active and time.monotonic() < deadline:
        time.sleep(0.02)
    runtime.ws.close()
    runtime.ws.open(root)
    response = client.post(f"/api/v1/agent/runs/{initial['id']}:continue", json={"request_id": "recover"})
    assert response.status_code == 202, response.text
    continued = wait_run(client, response.json()["id"])
    assert continued["status"] == "completed", continued
    assert len(runtime.jobs.list()) == 2  # Source import and exactly one resample.
    again = wait_run(client, start(client, observation_id=observation["observation"]["id"])["id"])
    assert again["status"] == "completed", again
    assert len(runtime.jobs.list()) == 3
    assert runtime.repository.load_messages(initial["id"])


def test_classic_http_idempotency_key_survives_response_loss(client, observation, source):
    request = {"type": "preprocess", "params": {
        "tool": "resample", "observation_id": observation["observation"]["id"],
        "inputs": [{"dataset_id": source["id"]}], "resolution": 4,
    }}
    headers = {"Idempotency-Key": "classic-http-intent"}
    first = client.post("/api/v1/jobs", json=request, headers=headers)
    assert first.status_code == 200, first.text
    second = client.post("/api/v1/jobs", json=request, headers=headers)
    assert second.status_code == 200 and first.json()["id"] == second.json()["id"]
    changed = json.loads(json.dumps(request))
    changed["params"]["resolution"] = 3
    assert client.post("/api/v1/jobs", json=changed, headers=headers).status_code == 409
    assert wait_job(client, first.json()["id"])["state"] == "succeeded"


def test_parent_consumes_registered_output_from_completed_child(client, observation, source):
    from app.preprocess.tools import Request
    from app.services.observations import observation_summary
    from app.services.preprocessing import submit_preprocessing

    configure(client)
    runtime = client.app.state.agent_runtime
    observation_id = observation["observation"]["id"]
    original_context = observation_summary(runtime.ws, observation_id).model_dump(mode="json")
    parent = runtime.repository.create_run("parent-derived", {
        "prompt": "继续处理子任务的派生产物", "observation_id": observation_id,
        "context": original_context,
    }, runtime.config.read().model_dump(mode="json"))
    child = runtime.repository.create_run("completed-child", {
        "prompt": "独立预处理", "observation_id": observation_id,
        "conversation_id": parent["conversation_id"], "parent_run_id": parent["id"],
        "root_run_id": parent["root_run_id"], "context": original_context,
    }, parent["model_snapshot"])
    first = submit_preprocessing(
        runtime.ws, runtime.jobs, runtime.access, runtime.plots,
        Request.model_validate({"type": "preprocess", "params": {
            "tool": "resample", "observation_id": observation_id,
            "inputs": [{"dataset_id": source["id"]}], "resolution": 2,
        }}), operation_key="child-resample", owner_run_id=child["id"],
    )
    finished = wait_job(client, first["id"])
    assert finished["state"] == "succeeded", finished
    runtime.repository.update_run(child["id"], status="completed")
    derived_id = finished["result"]["dataset_ids"][0]
    derived = runtime.ws.get("dataset", derived_id)
    assert all(item["id"] != derived_id for item in parent["context"]["datasets"])
    submitted = False

    async def stream(_messages, info):
        nonlocal submitted
        if "submit_preprocess" not in {item.name for item in info.function_tools}:
            yield tool("load_capability", {"id": "domain_compute"}, "parent-load")
        elif not submitted:
            submitted = True
            yield tool("submit_preprocess", {
                "request": {"type": "preprocess", "params": {
                    "tool": "resample", "observation_id": observation_id,
                    "inputs": [{"dataset_id": derived_id}], "resolution": 4,
                }}, "input_revisions": {derived_id: derived["updated_at"]},
            }, "parent-resample")
        else:
            yield "父任务已受理派生产物"

    runtime.model_factory = lambda _config: FunctionModel(stream_function=stream)
    client.portal.call(lambda: runtime._schedule(parent, runtime._binding()))
    result = wait_run(client, parent["id"])
    assert result["status"] == "completed", result
    parent_jobs = [job for job in runtime.jobs.list() if job.get("owner_run_id") == parent["id"]]
    assert len(parent_jobs) == 1
    second = wait_job(client, parent_jobs[0]["id"])
    assert second["state"] == "succeeded", second
    final_output = runtime.ws.get("dataset", second["result"]["dataset_ids"][0])
    with rasterio.open(runtime.ws.require() / final_output["data"]["path_rel"]) as raster:
        assert (raster.width, raster.height) == (256, 256)
    assert runtime.repository.get_run(parent["id"])["context"] == original_context


def test_unbound_run_can_read_but_cannot_submit_preprocessing(client, observation, source):
    from pydantic_ai.messages import ToolReturnPart

    configure(client)
    stage = 0
    results = []

    async def stream(messages, _info):
        nonlocal stage
        results.extend(part for message in messages for part in message.parts
                       if isinstance(part, ToolReturnPart))
        calls = [
            ("read_observation", {"observation_id": observation["observation"]["id"]}),
            ("load_capability", {"id": "domain_compute"}),
            ("submit_preprocess", {"request": {"type": "preprocess", "params": {
                "tool": "resample", "observation_id": observation["observation"]["id"],
                "inputs": [{"dataset_id": source["id"]}], "resolution": 2,
            }}}),
        ]
        if stage < len(calls):
            name, args = calls[stage]
            stage += 1
            yield tool(name, args, "unbound-" + str(stage))
        else:
            yield "需先绑定观测"

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _config: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client)["id"])
    assert run["status"] == "completed", run
    assert any(part.tool_name == "read_observation" and part.outcome == "success" for part in results)
    assert any(part.tool_name == "submit_preprocess" and part.outcome == "retried" for part in results)
    assert len(runtime.jobs.list()) == 1  # Only the source import; no unbound write.
    assert runtime.repository.get_run(run["id"])["observation_id"] is None
