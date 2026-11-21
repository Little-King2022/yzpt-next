from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic_ai.exceptions import ApprovalRequired
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import install_model, tool_results

from app.capabilities import file_removal
from app.capabilities.context import AgentDependencies
from app.capabilities.files import FileRemovalResult, file_tools
from app.core import UserError


def context(client, *, read_only=False, approved=False):
    workspace = client.app.state.workspace
    return SimpleNamespace(deps=AgentDependencies(
        workspace, "file-test", None, lambda: None, read_only=read_only,
    ), tool_call_approved=approved)


def test_default_trash_and_partial_failure_never_fall_back_to_unlink(client, monkeypatch, tmp_path):
    ctx = context(client)
    root = ctx.deps.workspace.require()
    output = root / "文档 输出"
    output.mkdir()
    names = ["标志.svg", "被占用.png", "保留.docx"]
    for name in names:
        (output / name).write_bytes(b"fixture")
    trash = tmp_path / "trash"
    trash.mkdir()

    def send(path: Path):
        if path.name == names[1]:
            raise UserError("回收站不可用", "trash_unavailable", 409)
        path.rename(trash / path.name)

    monkeypatch.setattr(file_removal, "move_to_system_trash", send)
    delete = file_tools().tools["delete_files"].function
    result = delete(ctx, [f"文档 输出\\{names[0]}", f"文档 输出/{names[1]}", "不存在.svg"])
    assert result.mode == "trash"
    assert [item.status for item in result.items] == ["trashed", "failed", "missing"]
    assert result.items[1].code == "trash_unavailable"
    assert (trash / names[0]).read_bytes() == b"fixture"
    assert sorted(item.name for item in output.iterdir()) == sorted(names[1:])
    retry = delete(ctx, [f"文档 输出/{names[0]}"])
    assert retry.items[0].status == "missing"


def test_protected_paths_and_nonregular_targets_abort_preflight(client, monkeypatch):
    ctx = context(client)
    root = ctx.deps.workspace.require()
    ordinary = root / "输出.txt"
    ordinary.write_bytes(b"keep")
    monkeypatch.setattr(file_removal, "move_to_system_trash", lambda p: pytest.fail(f"Unexpected move: {p}"))
    delete = file_tools().tools["delete_files"].function
    for target in ("yzpt.db", "yzpt.db-wal", "attachments/input.jpg", "results/phenotyping/file.csv",
                   ".agent-code/file.py", "results/agent/example/steps/state.json", "..", "rasters"):
        with pytest.raises(UserError):
            delete(ctx, [ordinary.name, target])
    folder = root / "普通目录"
    folder.mkdir()
    with pytest.raises(UserError, match="普通文件"):
        delete(ctx, [ordinary.name, folder.name])
    alias = root / "linked.txt"
    alias.hardlink_to(ordinary)
    with pytest.raises(UserError, match="普通文件"):
        delete(ctx, [alias.name])
    assert ordinary.read_bytes() == b"keep"


def test_permanent_mode_waits_for_approval_and_respects_read_only(client, monkeypatch):
    ctx = context(client)
    target = ctx.deps.workspace.require() / "废弃.txt"
    target.write_bytes(b"fixture")
    monkeypatch.setattr(file_removal, "move_to_system_trash", lambda p: pytest.fail(f"Unexpected move: {p}"))
    delete = file_tools().tools["delete_files"].function
    with pytest.raises(ApprovalRequired) as pending:
        delete(ctx, [target.name, f"./{target.name}"], "permanent")
    assert pending.value.metadata == {"action": "permanent_delete", "paths": [target.name]}
    with pytest.raises(UserError, match="项目|应用管理"):
        delete(ctx, ["yzpt.db"], "permanent")
    with pytest.raises(UserError, match="只读"):
        delete(context(client, read_only=True, approved=True), [target.name], "permanent")
    assert target.exists()
    assert delete(context(client, approved=True), [target.name], "permanent").items[0].status == "deleted"
    assert not target.exists()


def permanent_deletion_model(client, target, seen):
    async def stream(messages, _info):
        results = {item.tool_call_id: item for item in tool_results(messages)}
        if "discover" not in results:
            yield tool("discover_capabilities", {"capability_id": "native_files"}, "discover")
        elif "load" not in results:
            yield tool("load_capability", {"id": "native_files"}, "load")
        elif "remove" not in results:
            yield tool("delete_files", {"paths": [target.name], "mode": "permanent"}, "remove")
        else:
            seen["outcome"] = results["remove"].outcome
            seen["content"] = results["remove"].content
            yield "处理完成"

    install_model(client, stream)


@pytest.mark.parametrize("approved", [True, False])
def test_permanent_deletion_runs_only_after_user_decision(client, approved):
    configure(client)
    target = client.app.state.workspace.require() / "废弃文件.txt"
    target.write_bytes(b"fixture")
    seen = {}
    permanent_deletion_model(client, target, seen)
    waiting = wait_run(client, start(client, prompt="请永久删除废弃文件.txt")["id"])
    assert waiting["status"] == "waiting_approval", waiting
    [pending] = waiting["pending_approvals"]
    assert pending["tool_name"] == "delete_files" and pending["metadata"]["paths"] == [target.name]
    assert target.exists() and not seen
    tasks = client.get(f"/api/v1/agent/runs/{waiting['id']}/tasks").json()
    assert {task["id"]: task["status"] for task in tasks}["remove"] == "awaiting_approval"
    body = {"request_id": "approve-" + str(approved),
            "decisions": [{"tool_call_id": pending["tool_call_id"], "approved": approved}]}
    response = client.post(f"/api/v1/agent/runs/{waiting['id']}:approve", json=body)
    assert response.status_code == 202, response.text
    assert client.post(f"/api/v1/agent/runs/{waiting['id']}:approve", json=body).json()["id"] == response.json()["id"]
    resumed = wait_run(client, response.json()["id"])
    assert resumed["status"] == "completed", resumed
    record = client.app.state.agent_runtime.repository.get_run(resumed["id"])
    assert resumed["prompt"] == "" and record["predecessor_run_id"] == waiting["id"]
    assert client.get(f"/api/v1/agent/runs/{waiting['id']}").json()["status"] == "completed"
    previous = {task["id"]: task["status"] for task in client.get(f"/api/v1/agent/runs/{waiting['id']}/tasks").json()}
    assert previous.get("remove") == (None if approved else "cancelled")
    if approved:
        assert seen["outcome"] == "success" and not target.exists()
        assert FileRemovalResult.model_validate(seen["content"]).items[0].status == "deleted"
    else:
        assert seen["outcome"] == "denied" and target.exists()
    # A later decision never resumes the calls a second time.
    again = client.post(f"/api/v1/agent/runs/{waiting['id']}:approve", json=body | {"request_id": "again"})
    assert again.json()["id"] == resumed["id"]


def test_new_message_declines_unanswered_permanent_deletion(client):
    configure(client)
    target = client.app.state.workspace.require() / "废弃文件.txt"
    target.write_bytes(b"fixture")
    seen = {}
    permanent_deletion_model(client, target, seen)
    waiting = wait_run(client, start(client, prompt="请永久删除废弃文件.txt")["id"])
    assert waiting["status"] == "waiting_approval", waiting
    later = wait_run(client, start(client, prompt="先不删了", conversation_id=waiting["conversation_id"])["id"])
    assert later["status"] == "completed", later
    assert seen["content"] == {"status": "not_approved", "replay_allowed": False}
    assert target.exists()
    assert client.get(f"/api/v1/agent/runs/{waiting['id']}").json()["status"] == "completed"
    tasks = client.get(f"/api/v1/agent/runs/{waiting['id']}/tasks").json()
    assert {task["id"]: task["status"] for task in tasks}["remove"] == "cancelled"


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_posix_trash_adapter_reports_unavailable_without_removing_source(monkeypatch, tmp_path, platform):
    target = tmp_path / "中文 产物.txt"
    target.write_text("fixture", encoding="utf-8")
    received = []

    def unavailable(path):
        received.append(path)
        raise PermissionError("This volume has no trash directory")

    with monkeypatch.context() as patch:
        patch.setattr(file_removal.sys, "platform", platform)
        patch.setitem(file_removal.sys.modules, "send2trash", SimpleNamespace(send2trash=unavailable))
        with pytest.raises(UserError) as error:
            file_removal.remove_regular_file(target, "trash")
    assert error.value.code == "trash_unavailable"
    assert received == [str(target)] and target.read_text(encoding="utf-8") == "fixture"
