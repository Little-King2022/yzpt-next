"""Agent-facing project skill registration backed by the GUI's library service."""
from __future__ import annotations

from types import SimpleNamespace

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..capabilities.context import AgentDependencies
from ..core import UserError


def skill_tools(settings=None, *, read_only: bool = False) -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies](max_retries=3)

    def library(ctx):
        from .library import ToolLibrary

        ctx.deps.check_binding()
        return ToolLibrary(SimpleNamespace(ws=ctx.deps.workspace, settings=settings))

    @tools.tool
    def list_skill_library(ctx: RunContext[AgentDependencies], offset: int = 0,
                           identifier: str | None = None) -> dict:
        """List 50 skill summaries or read one exact library ID's content and revision.

        IDs use skill:project:<name> or skill:builtin:<name>. Read before updating.
        """
        lib = library(ctx)
        if identifier:
            try:
                entry = lib.get(identifier)
                if entry.kind != "skill":
                    raise ModelRetry("请使用技能条目 ID")
                return entry.model_dump(by_alias=True)
            except UserError as error:
                raise ModelRetry(error.title) from error
        entries = [item for item in lib.entries() if item.kind == "skill"]
        offset = max(0, offset)
        return {"entries": [item.model_dump(exclude={"source", "schema_", "parameters"})
                            for item in entries[offset:offset + 50]],
                "next_offset": offset + 50 if offset + 50 < len(entries) else None}

    if read_only:
        return tools

    @tools.tool
    def register_project_skill(ctx: RunContext[AgentDependencies], name: str, content: str,
                               expected_revision: str | None = None) -> dict:
        """Validate and register a reusable SKILL.md in the project's tool library.

        YAML must contain matching name and a meaningful description followed by instructions.
        New names omit expected_revision; updates must first read the exact project entry.
        Existing versions are archived, disabled state is preserved. No code is executed.
        Registration is immediately visible in the library; Harness loads it NEXT run.
        """
        from pydantic import ValidationError

        from .library import LibrarySkillSave

        lib = library(ctx)
        if ctx.deps.read_only:
            raise ModelRetry("只读任务不能登记技能")
        try:
            body = LibrarySkillSave(name=name, content=content, expected_revision=expected_revision)
            # A replay after a successful write is a no-op, not a second version.
            existing = next((e for e in lib.entries(details=True)
                             if e.id == "skill:project:" + name), None)
            if existing and existing.source == content:
                entry = existing
            else:
                entry = lib.register_skill(body)
        except ValidationError as error:
            raise ModelRetry("技能名称须为小写字母/数字/连字符，正文长度为 10–100000 字符") from error
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {"registered": True, "id": entry.id, "name": entry.name,
                "revision": entry.revision, "path": entry.path, "enabled": entry.enabled,
                "available_from": "next_run", "validation": "format_only"}

    return tools
