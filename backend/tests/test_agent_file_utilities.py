"""Project file tools work with the real Windows path and artifact guards."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry

from app.capabilities.context import AgentDependencies
from app.capabilities.files import file_tools
from app.core import UserError


@pytest.fixture
def project_files(client):
    workspace = client.app.state.workspace
    deps = AgentDependencies(workspace, "file-tools", None, lambda: None)
    context = SimpleNamespace(deps=deps, run_id=deps.run_id)
    tools = {name: tool.function for name, tool in file_tools().tools.items()}
    return workspace.require(), context, tools


def test_file_metadata_glob_and_literal_search_are_paged(project_files):
    root, ctx, tools = project_files
    top = root / "中文 记录"
    child = top / "子目录"
    child.mkdir(parents=True)
    data = "\ufeff采集数据\nReport(a) 样方一\nreport(a) 样方二\nreport a 样方三\n".encode("utf-8")
    first = top / "野外报告.txt"
    first.write_bytes(data)
    (child / "其他.txt").write_text("另一个文件", encoding="utf-8")
    (child / "provider-context.fernet").write_bytes(b"hidden")
    (child / ".agent-code").mkdir()
    (child / ".agent-code" / "draft.txt").write_text("private", encoding="utf-8")

    result = tools["stat_file"](ctx, "中文 记录/野外报告.txt")
    assert result.kind == "file" and result.size_bytes == len(data)
    assert tools["stat_file"](ctx, "中文 记录").kind == "directory"
    checksum = tools["hash_file"](ctx, result.path)
    assert checksum.sha256 == hashlib.sha256(data).hexdigest()

    page = tools["glob_files"](ctx, "中文 记录", "**/*.txt", limit=1)
    assert page.paths == ["中文 记录/野外报告.txt"] and page.next_offset == 1
    next_page = tools["glob_files"](ctx, "中文 记录", "*.txt", offset=page.next_offset, limit=1)
    assert next_page.paths == ["中文 记录/子目录/其他.txt"] and next_page.next_offset is None
    immediate = tools["glob_files"](ctx, "中文 记录", recursive=False)
    assert immediate.paths == ["中文 记录/野外报告.txt"]

    matches = tools["search_file_text"](ctx, result.path, "Report(a)", limit=1)
    assert [(hit.line, hit.text) for hit in matches.matches] == [(2, "Report(a) 样方一")]
    assert matches.next_offset == 2
    remaining = tools["search_file_text"](ctx, result.path, "Report(a)", offset=matches.next_offset)
    assert [hit.line for hit in remaining.matches] == [3] and remaining.next_offset is None
    strict = tools["search_file_text"](ctx, result.path, "Report(a)", case_sensitive=True)
    assert [hit.line for hit in strict.matches] == [2]
    with pytest.raises(UserError, match="不支持公开"):
        tools["hash_file"](ctx, "中文 记录/子目录/provider-context.fernet")


def test_copy_and_create_directory_preserve_existing_project_files(project_files):
    root, ctx, tools = project_files
    binary = b"unmodified binary content\x00\x83" * 1000
    source = root / "原始 文件.bin"
    source.write_bytes(binary)
    new_directory = tools["make_directory"](ctx, "整理结果")
    assert new_directory.created and new_directory.path == "整理结果"
    assert not tools["make_directory"](ctx, "整理结果").created

    copied = tools["copy_file"](ctx, source.name, "整理结果/副本.bin")
    assert copied.source == source.name and copied.path == "整理结果/副本.bin"
    assert copied.size_bytes == len(binary) and copied.sha256 == hashlib.sha256(binary).hexdigest()
    assert (root / copied.path).read_bytes() == source.read_bytes() == binary
    assert not list((root / new_directory.path).glob(".yzpt-copy-*"))

    (root / copied.path).write_bytes(b"existing")
    with pytest.raises(ModelRetry, match="已存在"):
        tools["copy_file"](ctx, source.name, copied.path)
    assert (root / copied.path).read_bytes() == b"existing"

    collision = root / "整理结果/并发副本.bin"
    checks = 0

    def create_competing_destination():
        nonlocal checks
        checks += 1
        if checks == 2:
            collision.write_bytes(b"competing writer")

    ctx.deps.check_binding = create_competing_destination
    with pytest.raises(ModelRetry, match="已存在"):
        tools["copy_file"](ctx, source.name, "整理结果/并发副本.bin")
    assert collision.read_bytes() == b"competing writer"
    assert not list(collision.parent.glob(".yzpt-copy-*"))
    ctx.deps.check_binding = lambda: None

    with pytest.raises(UserError) as invalid:
        tools["search_file_text"](ctx, source.name, "content")
    assert invalid.value.code == "file_not_utf8_text"

    with pytest.raises((UserError, ModelRetry)):
        tools["copy_file"](ctx, "yzpt.db", "整理结果/数据库副本")
    for path in ("../越界", "整理结果/provider-context.tmp"):
        with pytest.raises((UserError, ModelRetry)):
            tools["make_directory"](ctx, path)
    ctx.deps.read_only = True
    with pytest.raises(ModelRetry, match="只读模式"):
        tools["copy_file"](ctx, source.name, "整理结果/只读副本.bin")
    assert {p.name for p in (root / new_directory.path).iterdir()} == {"副本.bin", "并发副本.bin"}


def test_glob_does_not_traverse_linked_directories(project_files, tmp_path: Path):
    root, ctx, tools = project_files
    external = tmp_path / "outside"
    external.mkdir()
    (external / "external.txt").write_text("outside", encoding="utf-8")
    (root / "inside.txt").write_text("inside", encoding="utf-8")
    try:
        (root / "linked").symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlink creation is unavailable")
    assert tools["glob_files"](ctx, pattern="*.txt").paths == ["inside.txt"]
    with pytest.raises((UserError, ModelRetry)):
        tools["stat_file"](ctx, "linked/external.txt")
