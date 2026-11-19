from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..agent.artifacts import register_file
from ..agent.private_paths import is_private_agent_path
from ..core import UserError, inside, uid
from .context import AgentDependencies


class FileText(BaseModel):
    path: str
    text: str
    size_bytes: int
    truncated: bool
    sha256: str | None = None


class FileListing(BaseModel):
    entries: list[dict]
    next_offset: int | None = None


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
        target = resolve_file_reference(root, path)
        if is_private_agent_path(root / path.replace("\\", "/")) or is_private_agent_path(target):
            raise UserError("该文件不支持公开访问", "private_agent_file", 403)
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
        target = resolve_file_reference(root, path)
        if is_private_agent_path(root / path.replace("\\", "/")) or is_private_agent_path(target):
            raise UserError("该文件不支持公开访问", "private_agent_file", 403)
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

    return tools
