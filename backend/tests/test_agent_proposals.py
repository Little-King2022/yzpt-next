import copy
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from test_plots import save_payload

from app.agent.proposals import ProposalCreate, Proposals
from app.db import RunEvent
from app.plots import Plots


def setup_proposal(client, observation):
    ws = client.app.state.workspace
    saved = client.post("/api/v1/plots:batch", json=save_payload(client, observation)).json()
    runtime = client.app.state.agent_runtime
    run = runtime.repository.create_run(
        "proposal-test",
        {
            "prompt": "修改小区名称",
            "observation_id": observation["observation"]["id"],
            **ws.binding(),
        },
        {},
    )
    service = Proposals(ws, Plots(ws))
    context = service.context(observation["observation"]["id"])
    body = ProposalCreate(
        request_id="rename",
        run_id=run["id"],
        observation_id=observation["observation"]["id"],
        title="小区名称调整",
        base_revision=saved["revision"],
        base_draft_revision=context.draft_revision,
        changes=[{"plot_id": saved["features"][0]["id"], "properties": {"name": "复核小区"}}],
    )
    return service, body, saved


def test_proposal_auto_apply_idempotent_and_atomic_event(client, observation):
    service, body, saved = setup_proposal(client, observation)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: service.create(body), range(4)))
    assert len({result["id"] for result in results}) == 1
    assert all(result["state"] == "applied" for result in results)
    current = service.plots.collection(body.observation_id)
    assert current["revision"] == saved["revision"] + 1
    assert current["features"][0]["properties"]["name"] == "复核小区"
    assert json.dumps(current["features"][0]["geometry"], sort_keys=True) == json.dumps(
        saved["features"][0]["geometry"], sort_keys=True
    )
    with service.ws.session() as session:
        events = list(session.scalars(select(RunEvent)))
        applied = [
            event
            for event in events
            if event.data["type"] == "proposal.updated"
            and event.data["payload"]["state"] == "applied"
        ]
        assert len(applied) == 1
    snapshot = client.get("/api/v1/agent/snapshot").json()
    assert snapshot["proposals"][0]["state"] == "applied"
    assert "request_hash" not in snapshot["proposals"][0]


def test_dirty_draft_is_preserved_and_saved_conflict_rebases_to_new_preview(client, observation):
    service, body, saved = setup_proposal(client, observation)
    draft = copy.deepcopy(saved)
    draft.pop("warnings", None)
    draft["features"][0]["properties"]["name"] = "人工草稿"
    client.put("/api/v1/drafts/" + body.observation_id, json={"collection": draft})
    proposed = service.create(body)
    assert proposed["state"] == "conflict"
    assert "unsaved_draft" in proposed["conflicts"]
    assert service.plots.revision(body.observation_id) == saved["revision"]
    assert client.get("/api/v1/drafts/" + body.observation_id).json() == draft
    current = client.post(
        "/api/v1/plots:batch",
        json=draft
        | {
            "observation_id": body.observation_id,
            "field_id": observation["field"]["id"],
        },
    ).json()
    clean = {key: current[key] for key in ("type", "features", "crs", "revision")}
    client.put("/api/v1/drafts/" + body.observation_id, json={"collection": clean})
    conflicted = service.apply(proposed["id"])
    assert "saved_revision_changed" in conflicted["conflicts"]
    action = {"request_id": "rebase-1", "expected_version": conflicted["version"]}
    rebased = client.post(f"/api/v1/agent/proposals/{proposed['id']}:rebase", json=action).json()
    assert rebased["id"] != proposed["id"] and rebased["state"] == "pending"
    assert rebased["diff"][0]["before"]["properties"]["name"] == "人工草稿"
    assert service.plots.revision(body.observation_id) == current["revision"]
    response = client.post(
        f"/api/v1/agent/proposals/{rebased['id']}:apply",
        json={
            "request_id": "apply-rebased",
            "expected_version": rebased["version"],
        },
    )
    assert response.json()["state"] == "applied"
    assert service.plots.revision(body.observation_id) == current["revision"] + 1


def test_callback_failure_does_not_publish(client, observation, monkeypatch):
    service, body, saved = setup_proposal(client, observation)
    body.apply_if_current = False
    proposal = service.create(body)
    original = service._emit

    def fail(session, kind, data):
        if kind == "proposal.updated" and data["state"] == "applied":
            raise RuntimeError("injected crash before commit")
        return original(session, kind, data)

    monkeypatch.setattr(service, "_emit", fail)
    with pytest.raises(RuntimeError):
        service.apply(proposal["id"])
    assert service.plots.revision(body.observation_id) == saved["revision"]
    assert service.get(proposal["id"])["state"] == "pending"
    monkeypatch.setattr(service, "_emit", original)
    assert service.apply(proposal["id"])["state"] == "applied"


def test_handoff_blocks_apply_survives_reopen_and_records_manual_save(client, observation):
    service, body, _ = setup_proposal(client, observation)
    url = f"/api/v1/agent/runs/{body.run_id}/handoff"
    result = client.post(url, json={"request_id": "take", "action": "takeover"})
    assert result.status_code == 200 and result.json()["active"]
    proposal = service.create(body)
    assert proposal["state"] == "conflict" and "manual_takeover" in proposal["conflicts"]
    root = service.ws.require()
    client.post("/api/v1/workspace/close")
    client.post("/api/v1/workspace/open", json={"path": str(root)})
    assert client.get("/api/v1/agent/snapshot").json()["handoffs"][0]["active"]
    released = client.post(url, json={"request_id": "release", "action": "release"})
    assert not released.json()["active"]
    assert service.apply(proposal["id"])["state"] == "applied"
    with service.ws.session() as session:
        manual = [
            event.data["payload"]
            for event in session.scalars(select(RunEvent))
            if event.data["type"] == "manual.operation"
        ]
    assert any(event["operation"] == "plots.save" and event["actor"] == "human" for event in manual)
    assert {event["operation"] for event in manual} >= {"takeover", "release"}


def test_distinct_pending_proposals_cannot_overwrite_each_other(client, observation):
    service, body, saved = setup_proposal(client, observation)
    first = service.create(body.model_copy(update={"apply_if_current": False}))
    second = service.create(
        body.model_copy(update={"request_id": "second", "apply_if_current": False})
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(service.apply, [first["id"], second["id"]]))
    assert sorted(item["state"] for item in results) == ["applied", "conflict"]
    assert service.plots.revision(body.observation_id) == saved["revision"] + 1
    conflict = next(item for item in results if item["state"] == "conflict")
    assert "saved_revision_changed" in conflict["conflicts"]


def test_invalid_geometry_keeps_saved_plots_unchanged(client, observation):
    service, body, saved = setup_proposal(client, observation)
    from app.agent.proposals import PlotChange
    from app.core import UserError

    body.changes = [
        PlotChange(
            plot_id=saved["features"][0]["id"],
            geometry={
                "type": "Polygon",
                "coordinates": [[[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]],
            },
        )
    ]
    body.apply_if_current = False
    proposal = service.create(body)
    with pytest.raises(UserError):
        service.apply(proposal["id"])
    assert service.plots.revision(body.observation_id) == saved["revision"]
    assert service.get(proposal["id"])["state"] == "pending"


def test_harness_loads_and_applies_real_proposal_tool(client, observation):
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import FunctionModel
    from test_agent_harness import start, tool
    from test_agent_runtime import configure, wait_run

    service, body, saved = setup_proposal(client, observation)
    configure(client)

    async def stream(messages, info):
        results = {
            part.tool_name: part.content
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        }
        if "propose_plot_changes" in results:
            yield "修改已保存"
        elif "read_plot_context" in results:
            context = results["read_plot_context"]
            assert context.total_count == 1 and len(context.collection.features) == 1
            assert context.draft_revision == service.context(body.observation_id).draft_revision
            yield tool(
                "propose_plot_changes",
                {
                    "title": "更新小区名称",
                    "base_revision": context.collection.revision,
                    "base_draft_revision": context.draft_revision,
                    "changes": [
                        {"plot_id": saved["features"][0]["id"], "properties": {"name": "工具修改"}}
                    ],
                },
                "propose",
            )
        elif "read_plot_context" in {item.name for item in info.function_tools}:
            yield tool("read_plot_context", {"plot_ids": [saved["features"][0]["id"]]}, "read")
        else:
            yield tool("load_capability", {"id": "plot_proposals"}, "load")

    client.app.state.agent_runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client, observation_id=body.observation_id)["id"])
    assert run["status"] == "completed", run
    assert (
        service.plots.collection(body.observation_id)["features"][0]["properties"]["name"]
        == "工具修改"
    )
    assert service.list()[0]["state"] == "applied"


def test_clean_browser_draft_with_integer_coordinates_is_not_a_conflict(client, observation):
    from test_plots import template_payload

    collection = client.post("/api/v1/plot-templates", json=template_payload(angle=0)).json()
    saved = client.post(
        "/api/v1/plots:batch",
        json=collection
        | {
            "observation_id": observation["observation"]["id"],
            "field_id": observation["field"]["id"],
        },
    ).json()

    # JSON.stringify in the renderer normalizes 500000.0 to 500000.
    def browser_numbers(value):
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, list):
            return [browser_numbers(item) for item in value]
        if isinstance(value, dict):
            return {key: browser_numbers(item) for key, item in value.items()}
        return value

    client.put(
        "/api/v1/drafts/" + observation["observation"]["id"],
        json={"collection": browser_numbers(saved)},
    )
    service = Proposals(client.app.state.workspace, Plots(client.app.state.workspace))
    assert not service.context(observation["observation"]["id"]).has_unsaved_draft


def test_active_handoff_pauses_inference_and_keeps_owned_job_running(client, observation):
    import asyncio
    import threading

    from conftest import wait_job
    from pydantic_ai.models.function import FunctionModel
    from test_agent_harness import start, tool
    from test_agent_runtime import configure, wait_run

    configure(client)
    running = threading.Event()
    stage = 0

    async def stream(messages, info):
        nonlocal stage
        stage += 1
        if stage == 1:
            yield tool("load_capability", {"id": "domain_compute"}, "load")
        elif stage == 2:
            yield tool(
                "submit_native_job",
                {"script": "import time\ntime.sleep(30)", "max_runtime_seconds": 60},
                "job",
            )
        else:
            yield "正在核对作业"
            running.set()
            await asyncio.sleep(15)
            yield "核对结束"

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = start(client, observation_id=observation["observation"]["id"])
    assert running.wait(6)
    job = next(item for item in runtime.jobs.list() if item.get("owner_run_id") == run["id"])
    url = f"/api/v1/agent/runs/{run['id']}/handoff"
    assert client.post(url, json={"request_id": "take", "action": "takeover"}).json()["active"]
    assert wait_run(client, run["id"])["status"] == "paused"
    assert next(item for item in runtime.jobs.list() if item["id"] == job["id"])["state"] in {
        "queued",
        "running",
    }
    assert not client.post(url, json={"request_id": "release", "action": "release"}).json()[
        "active"
    ]
    assert runtime.repository.get_run(run["id"])["status"] == "paused"
    client.post(f"/api/v1/agent/runs/{run['id']}:cancel", json={"request_id": "cleanup"})
    assert wait_job(client, job["id"])["state"] == "cancelled"
