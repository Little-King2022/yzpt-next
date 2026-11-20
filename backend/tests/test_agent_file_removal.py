from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import install_model, tool_results

from app.capabilities import file_removal
from app.capabilities.context import AgentDependencies
from app.capabilities.files import FileRemovalResult, file_tools
from app.core import UserError


def context(client, *, read_only=False, permanent=False):
    workspace = client.app.state.workspace
    return SimpleNamespace(deps=AgentDependencies(
        workspace, "file-test", None, lambda: None, read_only=read_only,
        allow_permanent_file_removal=permanent,
    ))


@pytest.mark.parametrize(("prompt", "allowed"), [
    ("这些都没用了，可以删除", False),
    ("永久删除这三个文件", True),
    ("请直接删除 logo.svg", True),
    ("请删掉，别放进回收站", True),
    ("请永久删除附件，但不要永久删除报告", False),
    ("只移入回收站，别直接删除", False),
    ("除非我明确要求永久删除，否则都移到回收站", False),
    ("如果无法回收，才永久删除", False),
    ("如何永久删除文件？", False),
    ("请解释 `永久删除` 的含义", False),
    ("Please permanently delete this file.", True),
    ("Do not permanently delete this file.", False),
    ("If the trash is unavailable, permanently delete it.", False),
])
def test_only_explicit_user_intent_permits_permanent_deletion(prompt, allowed):
    assert file_removal.permanent_file_removal_requested(prompt) is allowed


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


def test_permanent_mode_permission_and_read_only(client, monkeypatch):
    ctx = context(client)
    target = ctx.deps.workspace.require() / "废弃.txt"
    target.write_bytes(b"fixture")
    monkeypatch.setattr(file_removal, "move_to_system_trash", lambda p: pytest.fail(f"Unexpected move: {p}"))
    delete = file_tools().tools["delete_files"].function
    with pytest.raises(ModelRetry, match="明确要求"):
        delete(ctx, [target.name], "permanent")
    with pytest.raises(UserError, match="只读"):
        delete(context(client, read_only=True, permanent=True), [target.name], "permanent")
    assert target.exists()
    assert delete(context(client, permanent=True), [target.name], "permanent").items[0].status == "deleted"
    assert not target.exists()


@pytest.mark.parametrize(("prompt", "expected"), [
    ("请删除废弃文件.txt", "retry"),
    ("请永久删除废弃文件.txt", "deleted"),
])
def test_live_harness_file_discovery_and_user_intent(client, prompt, expected):
    configure(client)
    target = client.app.state.workspace.require() / "废弃文件.txt"
    target.write_bytes(b"fixture")
    seen = {}

    async def stream(messages, _info):
        results = {item.tool_call_id: item for item in tool_results(messages)}
        if "discover" not in results:
            yield tool("discover_capabilities", {"capability_id": "native_files"}, "discover")
        elif "load" not in results:
            assert results["discover"].content[0]["capability_id"] == "native_files"
            yield tool("load_capability", {"id": "native_files"}, "load")
        elif "remove" not in results:
            yield tool("delete_files", {"paths": [target.name], "mode": "permanent"}, "remove")
        else:
            removal = results["remove"]
            seen["outcome"] = removal.outcome
            if removal.outcome == "success":
                seen["status"] = FileRemovalResult.model_validate(removal.content).items[0].status
            yield "处理完成"

    install_model(client, stream)
    run = wait_run(client, start(client, prompt=prompt)["id"])
    assert run["status"] == "completed", run
    if expected == "retry":
        assert seen["outcome"] == "retried" and target.exists()
    else:
        assert seen["status"] == expected and not target.exists()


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
