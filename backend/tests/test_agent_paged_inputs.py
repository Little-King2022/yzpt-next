import pytest
from conftest import wait_job
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_preprocess import source as source

from app.services.observations import observation_summary


@pytest.mark.parametrize(("legacy", "scenario"), [
    (False, "valid"), (False, "wrong_revision"), (False, "changed"), (False, "new_reference"),
    (True, "valid"), (True, "changed"), (True, "new_reference"),
])
def test_paginated_raster_binding(client, observation, source, monkeypatch, legacy, scenario):
    configure(client)
    runtime = client.app.state.agent_runtime
    workspace = runtime.ws
    observation_id = observation["observation"]["id"]
    for index in range(49):
        workspace.add("dataset", {"name": f"记录 {index}", "kind": "table"}, observation_id)
    tail = workspace.add("dataset", source["data"] | {"name": "第 51 个栅格"}, observation_id)
    assert [item.id for item in observation_summary(workspace, observation_id, offset=50).datasets] == [tail["id"]]

    if legacy:
        # Persist the format produced before private off-page bindings existed.
        run = runtime.repository.create_run("pre-index-run", {
            "prompt": "校正第 51 个栅格", "observation_id": observation_id,
            "context": observation_summary(workspace, observation_id).model_dump(mode="json"),
        }, runtime.config.read().model_dump(mode="json"))
    else:
        with monkeypatch.context() as patch:
            patch.setattr(runtime, "_schedule", lambda *_: None)
            run = start(client, observation_id=observation_id)
        assert "extra_dataset_revisions" not in run
        assert runtime.repository.get_run(run["id"])["extra_dataset_revisions"] == {tail["id"]: tail["updated_at"]}
    assert run["context"]["next_offset"] == len(run["context"]["datasets"]) == 50
    assert tail["id"] not in str(run["context"])
    if scenario == "changed":
        tail = workspace.update("dataset", tail["id"], {"name": "已修改"})
    if scenario == "new_reference":
        tail = workspace.add("dataset", source["data"] | {"name": "任务启动后添加"}, observation_id)

    version = "wrong" if scenario == "wrong_revision" else tail["updated_at"]
    tool_name = "calibrate_raster"
    params = {"dataset_id": tail["id"], "source_revision": version,
              "method": "gain_offset", "output_quantity": "toa_reflectance",
              "gains": [.0001] * 3, "offsets": [0] * 3}
    if scenario == "new_reference":
        tool_name = "register_raster"
        params = {"dataset_id": source["id"], "source_revision": source["updated_at"],
                  "reference_dataset_id": tail["id"], "reference_revision": version, "method": "automatic"}
    submitted = False
    replies = []

    async def stream(messages, info):
        nonlocal submitted
        if tool_name not in {item.name for item in info.function_tools}:
            yield tool("load_capability", {"id": "domain_compute"}, "load")
        elif not submitted:
            submitted = True
            yield tool(tool_name, params, "correction")
        else:
            replies.extend(part for message in messages for part in message.parts
                           if isinstance(part, ToolReturnPart) and part.tool_name == tool_name)
            yield "已核对影像版本"

    runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    if scenario == "new_reference":
        # The successor starts after the late import; only the original root defines its inputs.
        runtime.repository.update_run(run["id"], status="interrupted")
        response = client.post(f"/api/v1/agent/runs/{run['id']}:continue", json={"request_id": "resume"})
        assert response.status_code == 202, response.text
        run = response.json()
    else:
        client.portal.call(lambda: runtime._schedule(runtime.repository.get_run(run["id"]), runtime._binding()))
    assert wait_run(client, run["id"])["status"] == "completed"
    assert replies
    jobs = [job for job in runtime.jobs.list() if job.get("owner_run_id") == run["id"]]
    if scenario == "valid":
        assert replies[-1].outcome == "success"
        assert len(jobs) == 1
        job = wait_job(client, jobs[0]["id"])
        assert job["state"] == "succeeded", job
        assert job["params"]["inputs"][0]["dataset_id"] == tail["id"]
        assert job["params"]["inputs"][0]["revision"] == tail["updated_at"]
    else:
        assert replies[-1].outcome == "retried"
        assert "版本" in str(replies[-1].content) or "未绑定" in str(replies[-1].content)
        assert jobs == []
    if scenario == "changed" and not legacy:
        response = client.post(f"/api/v1/agent/runs/{run['id']}:continue", json={"request_id": "changed-input"})
        assert response.status_code == 409
        assert response.json()["code"] == "revision_conflict"
