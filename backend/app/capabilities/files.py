from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.toolsets import FunctionToolset

from ..agent.artifacts import register_file
from ..agent.private_paths import is_private_agent_path
from ..core import UserError, inside, uid
from .context import AgentDependencies
from .file_removal import RemovalMode, file_identity, mutation_path, remove_regular_file
from .file_utilities import register_file_utilities


class FileText(BaseModel):
    path: str
    text: str
    size_bytes: int
    truncated: bool
    sha256: str | None = None


class FileListing(BaseModel):
    entries: list[dict]
    next_offset: int | None = None


class FileRemovalItem(BaseModel):
    path: str
    status: Literal["trashed", "deleted", "missing", "failed"]
    code: str | None = None
    message: str | None = None


class FileRemovalResult(BaseModel):
    mode: RemovalMode
    items: list[FileRemovalItem]


def resolve_file_reference(root: Path, reference: str) -> Path:
    try:
        return inside(root, reference)
    except UserError as error:
        if error.code not in {"unsafe_path", "invalid_path"}:
            raise
        raise ModelRetry(
            "此路径无法在当前工具的工作区内访问。请使用已返回的工作区相对路径。"
            "在主页访问最近项目的数据前，须先打开该项目，并在项目对话中继续。"
        ) from error


def readable_file_path(root: Path, reference: str) -> Path:
    path = resolve_file_reference(root, reference)
    if is_private_agent_path(root / reference.replace("\\", "/")) or is_private_agent_path(path):
        raise UserError("该文件不支持公开访问", "private_agent_file", 403)
    return path


def file_tools() -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies](max_retries=2)

    @tools.tool
    def list_files(
        ctx: RunContext[AgentDependencies],
        path: str = "results",
        offset: int = 0,
    ) -> FileListing:
        """List up to 100 files in the current run's workspace using a relative path.

        Use "." for its root. A home conversation cannot list another project's files.
        """
        ctx.deps.check_binding()
        root = ctx.deps.workspace.require().resolve()
        target = readable_file_path(root, path)
        if not target.is_dir():
            raise ModelRetry("文件夹不存在，请根据已返回的文件引用核对路径")
        entries = sorted(
            (entry for entry in target.iterdir() if not is_private_agent_path(entry)),
            key=lambda entry: entry.name,
        )
        offset = max(offset, 0)
        page = entries[offset : offset + 100]
        return FileListing(
            entries=[
                {
                    "path": item.relative_to(root).as_posix(),
                    "directory": item.is_dir(),
                    "size_bytes": item.stat().st_size if item.is_file() else None,
                }
                for item in page
            ],
            next_offset=offset + len(page) if offset + len(page) < len(entries) else None,
        )

    @tools.tool
    def read_file(
        ctx: RunContext[AgentDependencies],
        path: str,
        max_bytes: int = Field(default=16384, ge=1, le=65536),
    ) -> FileText:
        """Read bounded UTF-8 text using a path returned by list_files in this run's workspace."""
        ctx.deps.check_binding()
        root = ctx.deps.workspace.require()
        target = readable_file_path(root, path)
        if not target.is_file():
            raise ModelRetry("文件不存在，请先列出父目录并使用实际文件引用")
        if target.suffix.lower() in {
            ".tif",
            ".tiff",
            ".onnx",
            ".db",
            ".gpkg",
            ".laz",
            ".las",
            ".dpapi",
        }:
            raise UserError("该文件须使用领域读取工具", "binary_domain_file")
        with target.open("rb") as stream:
            data = stream.read(max_bytes + 1)
        return FileText(
            path=target.relative_to(root.resolve()).as_posix(),
            text=data[:max_bytes].decode("utf-8", errors="replace"),
            size_bytes=target.stat().st_size,
            truncated=len(data) > max_bytes,
            sha256=hashlib.sha256(data).hexdigest() if len(data) <= max_bytes else None,
        )

    @tools.tool
    def write_file(
        ctx: RunContext[AgentDependencies],
        name: str,
        text: str,
    ) -> dict:
        """Create a versioned UTF-8 task file; returns a recorded artifact reference."""
        ctx.deps.check_binding()
        if ctx.deps.read_only:
            raise UserError("只读运行不能创建文件", "file_read_only", 403)
        if len(text.encode("utf-8")) > 1024 * 1024:
            raise UserError("任务文本文件过大", "file_too_large")
        run_id = ctx.run_id or ctx.deps.run_id
        root = inside(ctx.deps.workspace.require(), f"results/agent/{run_id}/files")
        root.mkdir(parents=True, exist_ok=True)
        target = resolve_file_reference(root, name)
        if is_private_agent_path(root / name.replace("\\", "/")) or is_private_agent_path(target):
            raise UserError("该文件名为内部保留名称", "private_agent_file", 403)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if target.exists():
            target = target.with_name(target.stem + "-" + digest[:12] + target.suffix)
        if target.exists():
            target = target.with_name(target.stem + "-" + uid() + target.suffix)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as stream:
            stream.write(text)
        return register_file(ctx.deps.workspace, run_id, target, "task_file")

    @tools.tool(sequential=True)
    def delete_files(
        ctx: RunContext[AgentDependencies],
        paths: Annotated[list[str], Field(min_length=1, max_length=100)],
        mode: RemovalMode = "trash",
    ) -> FileRemovalResult:
        """Move specified ordinary project files to the OS trash. Use exact paths from the
        user's request or a preceding file listing. Never use native execution as a deletion
        fallback. Set mode=permanent only if the user asked to bypass the trash; the user then
        confirms the listed files before anything is removed.
        This does not delete folders, links, research project data or registered tools.
        Report failures accurately and leave all unrelated files untouched."""
        deps = ctx.deps
        deps.check_binding()
        if deps.read_only:
            raise UserError("只读运行不能删除文件", "file_read_only", 403)
        if mode == "permanent" and not ctx.tool_call_approved:
            root = deps.workspace.require().resolve()
            targets = dict.fromkeys(mutation_path(root, item).relative_to(root).as_posix() for item in paths)
            raise ApprovalRequired(metadata={"action": "permanent_delete", "paths": list(targets)})
        with deps.workspace.lock:
            deps.check_binding()
            root = deps.workspace.require().resolve()
            prepared: dict[Path, tuple[int, int, int, int] | None] = {}
            for reference in paths:
                path = mutation_path(root, reference)
                try:
                    prepared[path] = file_identity(path)
                except FileNotFoundError:
                    prepared[path] = None
                except OSError as error:
                    raise UserError("无法核对待处理文件", "file_access_failed", 409) from error
            items = []
            for path, expected in prepared.items():
                relative = path.relative_to(root).as_posix()
                if expected is None:
                    items.append(FileRemovalItem(path=relative, status="missing", message="文件已不在原位置"))
                    continue
                try:
                    current = mutation_path(root, relative)
                    if file_identity(current) != expected:
                        raise UserError("文件在操作前发生变化", "file_revision_conflict", 409)
                    remove_regular_file(current, mode)
                except FileNotFoundError:
                    items.append(FileRemovalItem(path=relative, status="missing", message="文件已不在原位置"))
                except UserError as error:
                    items.append(FileRemovalItem(path=relative, status="failed", code=error.code, message=error.title))
                except OSError:
                    items.append(FileRemovalItem(path=relative, status="failed", code="file_access_failed",
                                                 message="无法访问此文件"))
                else:
                    items.append(FileRemovalItem(path=relative, status="trashed" if mode == "trash" else "deleted"))
        return FileRemovalResult(mode=mode, items=items)

    register_file_utilities(tools, resolve_path=readable_file_path, mutation_path=mutation_path)
    return tools
