"""Selective projections retain the original public task semantics."""

import pytest
from test_agent_persistence import workspace_at

from app.agent.repository import AgentRepository
from app.agent.tasks import run_tasks
from app.core import UserError


def test_tasks_exclude_internal_runs_and_missing_successors_remain_cancelled(tmp_path):
    ws = workspace_at(tmp_path / "tasks")
    repo = AgentRepository(ws)
    private = repo.create_run("private", {"prompt": "巡检", "conversation_id": "bot-heartbeat-internal"}, {})
    with pytest.raises(UserError) as caught:
        run_tasks(repo, private["id"])
    assert caught.value.code == "agent_run_not_found"
    run = repo.create_run("public", {"prompt": "读取"}, {})
    repo.append_event(run["id"], "tool.started", {"toolCallId": "call", "toolName": "read"})
    repo.update_run(run["id"], status="completed", pending_approvals=[{"tool_call_id": "call"}],
                    continuation_run_id="removed-successor")
    assert run_tasks(repo, run["id"])[0].status == "cancelled"
    ws.close()


def test_task_projection_queries_only_relevant_events_and_keeps_child_order(tmp_path, monkeypatch):
    ws = workspace_at(tmp_path / "children")
    repo = AgentRepository(ws)
    run = repo.create_run("parent", {"prompt": "核查"}, {})
    child = repo.create_run("child", {"prompt": "独立核查", "conversation_id": run["conversation_id"],
                                       "parent_run_id": run["id"]}, {})
    repo.append_event(run["id"], "tool.started", {"toolCallId": "delegate", "toolName": "delegate"})
    repo.append_event(run["id"], "subrun.created", {"child_run_id": child["id"], "prompt": "核查"})
    repo.append_event(child["id"], "tool.started", {"toolCallId": "read", "toolName": "read"})
    repo.append_event(child["id"], "agui", {"type": "TEXT_MESSAGE_CONTENT", "delta": "unrelated"})
    observed = []
    original = repo.list_events

    def selective(identifier, after=0, limit=1000, **kwargs):
        assert kwargs["event_types"] == (
            "tool.started", "tool.finished", "tool.failed", "subrun.created", "subrun.finished",
        )
        result = original(identifier, after, limit, **kwargs)
        observed.extend(event["type"] for event in result)
        return result

    monkeypatch.setattr(repo, "list_events", selective)
    monkeypatch.setattr(repo, "list_runs", lambda: pytest.fail("Task projection loaded unrelated runs"))
    tasks = run_tasks(repo, run["id"])
    assert [task.id for task in tasks] == ["delegate", "subrun:" + child["id"], "read"]
    assert tasks[-1].parent_task_id == "subrun:" + child["id"]
    assert "agui" not in observed
    ws.close()
