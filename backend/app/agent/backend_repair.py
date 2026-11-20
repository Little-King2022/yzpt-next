"""Agent tools for staged maintenance of the development backend."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..capabilities.context import AgentDependencies
from ..core import UserError, uid
from .code_workspace import CODE_ACTIVITY, CodeDraftStore, read_code_draft

REPAIR_GUIDE = """
Use backend_maintenance only for a user-authorized application source change. Load it to open
the managed source into a versioned draft, then load code_workspace to read or edit that draft.
This applies to single comments and other small edits. code_workspace cannot see the application
checkout until you open the source with open_backend_source. Use its returned draft_path, including
when the user provided a Windows path with backslashes.
Do not write application source or restart the application via execute_native, shell scripts, or
worker Jobs. Use stage_backend_repair with the exact draft hashes and relevant targeted pytest
selectors. It queues a restart after this run and other work finish. Finish the turn after staging;
describe it as queued until read_backend_repair confirms the outcome in a subsequent turn.
If an applied change must be reverted, use queue_backend_rollback. For an existing uncommitted
change, show_backend_diff presents the checkout's actual Git diff with no writes or restarts.
"""
REPAIR_UNAVAILABLE_GUIDE = """
code_workspace works on conversation drafts. It does not edit the application checkout.
When backend_maintenance is unavailable, explain that managed application source editing requires
the current Electron development supervisor. Do not use execute_native or a worker Job to bypass
the draft, diff and rollback workflow for an application source change.
"""
PREVIEW_LINES = 240

RepairState = Literal["queued", "applying", "applied", "rolled_back", "rejected", "rollback_failed"]
SourcePaths = Annotated[list[str], Field(min_length=1, max_length=32)]
TestSelectors = Annotated[list[str], Field(max_length=16)]


class RepairStatus(BaseModel):
    state: RepairState
    paths: list[str]
    diff: str | None = None


class DraftRevision(BaseModel):
    path: str
    expected_hash: str


def repair_enabled() -> bool:
    # Only Electron's development launcher provides the independent supervisor.
    return os.environ.get("YZPT_MANAGED_BACKEND") == "1"


def source_name(path: str) -> str:
    return path.replace("\\", "/").removeprefix("backend/")


def journal(settings):
    from repair_supervisor import RepairJournal

    return RepairJournal(Path(__file__).resolve().parents[2], settings.directory)


def repair_record(settings, workspace, identifier: str) -> dict:
    from repair_supervisor import RepairError

    try:
        record = journal(settings).record(identifier)
    except RepairError as error:
        raise UserError("后端修订记录不存在或不可读", "repair_not_found", 404) from error
    if not workspace.path or record["workspace_path"] != str(workspace.path):
        raise UserError("后端修订属于其他项目", "repair_wrong_project", 409)
    return record


def unified_patch(path: str, before: bytes | None, after: bytes | None) -> str:
    def lines(value: bytes | None) -> list[str]:
        return value.decode("utf-8-sig").replace("\r\n", "\n").splitlines(keepends=True) if value is not None else []

    old_name = f"a/backend/{path}" if before is not None else "/dev/null"
    new_name = f"b/backend/{path}" if after is not None else "/dev/null"
    patch = difflib.unified_diff(lines(before), lines(after), fromfile=old_name, tofile=new_name)
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in patch)


def repair_status(settings, workspace, identifier: str, path: str | None = None) -> RepairStatus:
    record = repair_record(settings, workspace, identifier)
    source_paths = [f"backend/{item['path']}" for item in record["files"]]
    patch = None
    if path is not None:
        if path not in source_paths:
            raise UserError("该文件不属于此次修订", "repair_source_missing", 404)
        source = path.removeprefix("backend/")
        before, after = journal(settings).versions(record)[source]
        patch = unified_patch(source, before, after)
    return RepairStatus(state=record["state"], paths=source_paths, diff=patch)


def repair_tools(settings, publish: Callable[[str, dict], None]) -> FunctionToolset:
    from repair_supervisor import RepairError, confined, digest, write_json

    tools = FunctionToolset[AgentDependencies](max_retries=2)

    def bind(ctx: RunContext[AgentDependencies]) -> tuple[str, str]:
        ctx.deps.check_binding()
        if not repair_enabled() or ctx.deps.read_only or not ctx.deps.conversation_id:
            raise ModelRetry("当前后端没有可用的开发修订监督器或运行处于只读模式")
        return str(ctx.deps.workspace.require()), ctx.deps.conversation_id

    def publish_change(ctx: RunContext[AgentDependencies], path: str, **payload) -> None:
        publish(ctx.deps.run_id, {
            "type": "ACTIVITY_SNAPSHOT", "activityType": CODE_ACTIVITY, "messageId": "code-" + uid(),
            "content": {"path": path, "diagnostics": [], "operation": "edit",
                        "diff": "", "truncated": False, "content_hash": "", **payload},
        })

    def opened_sources(workspace_path: str, session: str) -> Path:
        maint = journal(settings).directory
        folder = confined(maint, "draft-bases")
        folder.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(f"{workspace_path}\0{session}".encode("utf-8")).hexdigest()
        return confined(folder, key + ".json")

    @tools.tool
    def open_backend_source(ctx: RunContext[AgentDependencies], path: str, create: bool = False) -> dict:
        """Open backend/app/**/*.py or backend/tests/test_*.py as a session draft. To add a file,
        set create=true for an absent filename in an existing directory. Edit it via code_workspace."""
        workspace, session = bind(ctx)
        name = source_name(path)
        location = f"backend/{name}"
        maint = journal(settings)
        try:
            with ctx.deps.workspace.lock:
                raw = maint.read(maint.source(name))
                if raw is None and not create:
                    raise RepairError("The application source does not exist. Use create=true for a new module.")
                bases = opened_sources(workspace, session)
                metadata = json.loads(bases.read_text(encoding="utf-8")) if bases.exists() else {}
                store = CodeDraftStore(ctx.deps.workspace, session)
                existing = store.resolve(location, directory=True)
                if existing.is_file() and location in metadata:
                    draft = store.get(location)
                    if metadata[location] != digest(raw) and draft.source.encode("utf-8") != raw:
                        raise RepairError("The source was edited after this draft was opened. Preserve and reconcile the draft.")
                else:
                    draft = store.seed(location, (raw or b"").decode("utf-8"))
                metadata[location] = digest(raw)
                write_json(bases, metadata)
        except (RepairError, OSError, ValueError) as error:
            raise ModelRetry(str(error)) from error
        publish_change(ctx, location, content_hash=draft.content_hash, draft_path=location, operation="write")
        return {"draft_path": location, "content_hash": draft.content_hash,
                "base_exists": raw is not None, "diagnostics": draft.diagnostics}

    def stage(ctx: RunContext[AgentDependencies], changes: dict,
              tests: list[str], reason: str, rollback_of: str | None = None) -> dict:
        workspace, session = bind(ctx)
        maint = journal(settings)
        if any(maint.record(item)["state"] in {"queued", "applying"} for item in maint.ids()):
            raise ModelRetry("已有后端修订正在等待或应用，请先查询其状态")
        identifier = uid()
        try:
            record = maint.stage(identifier, {
                "workspace_path": workspace, "conversation_id": session, "run_id": ctx.deps.run_id,
                "reason": reason, "rollback_of": rollback_of,
            }, changes, tests)
        except SyntaxError as error:
            raise ModelRetry(f"{error.filename}:{error.lineno}:{error.offset} {error.msg}") from error
        except (RepairError, OSError, ValueError) as error:
            raise ModelRetry(str(error)) from error
        for path, (before, after) in changes.items():
            diff = unified_patch(path, before, after)
            truncated = len(diff.splitlines()) > PREVIEW_LINES
            publish_change(ctx, f"backend/{path}", diff="" if truncated else diff, truncated=truncated,
                           editable=False, repair_id=identifier, repair_state="queued")
        print(f"YZPT_MAINTENANCE_REQUEST={identifier}", flush=True)
        return {"repair_id": identifier, "state": record["state"], "paths": list(changes),
                "next_step": "Finish this turn. The supervisor will check for idle work, verify and restart."}

    @tools.tool(sequential=True)
    def stage_backend_repair(
        ctx: RunContext[AgentDependencies],
        files: Annotated[list[DraftRevision], Field(min_length=1, max_length=32)],
        reason: Annotated[str, Field(min_length=1, max_length=300)],
        tests: TestSelectors | None = None,
    ) -> dict:
        """Queue reviewed drafts for a supervised backend restart. Pass current hashes and relevant tests.
        Syntax and source revisions are checked first. Exit the turn and check status after reconnection."""
        workspace, session = bind(ctx)
        maint = journal(settings)
        with ctx.deps.workspace.lock:
            bases = opened_sources(workspace, session)
            metadata = json.loads(bases.read_text(encoding="utf-8")) if bases.exists() else {}
            changes: dict[str, tuple[bytes | None, bytes | None]] = {}
            for file in files:
                name = source_name(file.path)
                path = f"backend/{name}"
                if path not in metadata or name in changes or not file.expected_hash:
                    raise ModelRetry("请传入 open_backend_source 打开的唯一草稿路径及最新内容哈希")
                try:
                    before = maint.read(maint.source(name))
                except RepairError as error:
                    raise ModelRetry(str(error)) from error
                if digest(before) != metadata[path]:
                    raise ModelRetry(f"源码已被其他操作修改（{path}），请核对变更后重新准备草稿")
                source = read_code_draft(ctx.deps, path, file.expected_hash)
                changes[name] = before, source.encode("utf-8")
            return stage(ctx, changes, tests or [], reason)

    @tools.tool
    def read_backend_repair(ctx: RunContext[AgentDependencies], repair_id: str) -> dict:
        """Read the actual application, restart, or rollback status after the service is available."""
        bind(ctx)
        record = repair_record(settings, ctx.deps.workspace, repair_id)
        return {"state": record["state"], "message": record["message"],
                "paths": [f"backend/{item['path']}" for item in record["files"]]}

    @tools.tool(sequential=True)
    def queue_backend_rollback(ctx: RunContext[AgentDependencies], repair_id: str,
                               reason: Annotated[str, Field(min_length=1, max_length=300)]) -> dict:
        """Revert an applied repair and restart via the same supervisor. Reject any diverged files."""
        bind(ctx)
        maint = journal(settings)
        with ctx.deps.workspace.lock:
            record = repair_record(settings, ctx.deps.workspace, repair_id)
            if record["state"] != "applied":
                raise ModelRetry("仅可撤回已生效的修订")
            changes = {path: (after, before) for path, (before, after) in maint.versions(record).items()}
            return stage(ctx, changes, [], reason, rollback_of=repair_id)

    @tools.tool
    def show_backend_diff(ctx: RunContext[AgentDependencies], paths: SourcePaths) -> dict:
        """Show the Git baseline diff of explicitly named local backend files. It does not modify them."""
        bind(ctx)
        maint = journal(settings)
        shown = []
        for item in dict.fromkeys(paths):
            name = source_name(item)
            try:
                source = maint.source(name)
                result = subprocess.run(
                    ["git", "diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", name],
                    cwd=maint.backend, capture_output=True, timeout=10, check=True,
                )
            except (RepairError, OSError, subprocess.SubprocessError) as error:
                raise ModelRetry("无法读取指定文件的 Git 修改差异") from error
            if result.stdout:
                path = f"backend/{source.relative_to(maint.backend).as_posix()}"
                publish_change(ctx, path, diff=result.stdout.decode("utf-8", errors="replace"), editable=False)
                shown.append(path)
        return {"shown": shown}

    return tools
