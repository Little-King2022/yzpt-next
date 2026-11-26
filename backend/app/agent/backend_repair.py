"""Agent tools for staged maintenance of application source code."""

from __future__ import annotations

import difflib
import fnmatch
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
Use backend_maintenance for a user-authorized application source change or to repair a reproducible
capability gap that blocks the user's active task. A tool that belongs to another Agent by design,
such as CV training in 模型工坊, is not a gap: route the user there instead. Load it to open
the managed source into a versioned draft, then load code_workspace to read or edit that draft.
This applies to single comments and other small edits. code_workspace cannot see the application
checkout until you open the source with open_backend_source. Never guess source paths: use
list_application_sources, find_application_sources or search_application_source first, then open an
exact returned file. Use its returned draft_path, including when a Windows path used backslashes.
Do not write application source or restart the application via execute_native, shell scripts, or
worker Jobs. Use stage_backend_repair with the exact draft hashes and relevant targeted pytest
selectors. Desktop source is automatically typechecked; never build Vue for verification. It queues
a supervised apply after this run and other work finish. Finish the turn after staging;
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
SOURCE_SEARCH_BYTES = 2 * 1024 * 1024
MANAGED_SOURCE_ROOTS = (
    "backend/app", "backend/tests", "apps/desktop/src", "apps/desktop/electron",
    "resources/agent-skills",
)

RepairState = Literal["queued", "applying", "applied", "rolled_back", "rejected", "rollback_failed"]
SourcePaths = Annotated[list[str], Field(min_length=1, max_length=32)]
TestSelectors = Annotated[list[str], Field(max_length=16)]
SourceScopes = Annotated[list[str], Field(min_length=1, max_length=16)]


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
    normalized = path.replace("\\", "/")
    return normalized.removeprefix("backend/") if normalized.startswith("backend/") else normalized


def display_name(path: str) -> str:
    return path if path.startswith(("apps/", "resources/")) else f"backend/{path}"


def managed_source_paths(maint) -> list[str]:
    """Return every source path accepted by the independent repair supervisor."""
    from repair_supervisor import RepairError

    roots = (
        ("backend/app", maint.backend / "app"),
        ("backend/tests", maint.backend / "tests"),
        ("apps/desktop/src", maint.root / "apps/desktop/src"),
        ("apps/desktop/electron", maint.root / "apps/desktop/electron"),
        ("resources/agent-skills", maint.root / "resources/agent-skills"),
    )
    result = []
    for prefix, root in roots:
        if not root.is_dir() or root.is_symlink():
            continue
        for candidate in root.rglob("*"):
            if not candidate.is_file():
                continue
            display = f"{prefix}/{candidate.relative_to(root).as_posix()}"
            try:
                maint.source(source_name(display))
            except (RepairError, OSError, ValueError):
                continue
            result.append(display)
    return sorted(set(result))


def list_managed_sources(maint, path: str = "", offset: int = 0, limit: int = 100) -> dict:
    normalized = path.replace("\\", "/").strip("/")
    if normalized and not any(
        normalized == root or normalized.startswith(root + "/") for root in MANAGED_SOURCE_ROOTS
    ):
        raise ValueError("Choose a managed application source root or one of its children.")
    sources = managed_source_paths(maint)
    if not normalized:
        entries = [{"path": root, "kind": "directory"} for root in MANAGED_SOURCE_ROOTS]
    elif normalized in sources:
        entries = [{"path": normalized, "kind": "source"}]
    else:
        prefix = normalized + "/"
        children: dict[str, str] = {}
        for source in sources:
            if not source.startswith(prefix):
                continue
            tail = source[len(prefix):]
            child = tail.split("/", 1)[0]
            child_path = prefix + child
            children[child_path] = "directory" if "/" in tail else "source"
        entries = [{"path": item, "kind": kind} for item, kind in sorted(children.items())]
    offset = max(offset, 0)
    limit = max(1, min(limit, 200))
    page = entries[offset:offset + limit]
    return {"entries": page, "next_offset": offset + len(page) if offset + len(page) < len(entries) else None}


def find_managed_sources(maint, pattern: str, limit: int = 100) -> list[str]:
    pattern = pattern.replace("\\", "/").strip()
    if not pattern or len(pattern) > 300:
        raise ValueError("Provide a source path glob up to 300 characters.")
    folded = pattern.casefold()
    matches = [path for path in managed_source_paths(maint)
               if fnmatch.fnmatch(path.casefold(), folded)
               or fnmatch.fnmatch(Path(path).name.casefold(), folded)]
    return matches[:max(1, min(limit, 200))]


def search_managed_sources(
    maint, query: str, scopes: list[str] | None = None, limit: int = 50,
) -> list[dict]:
    query = query.strip()
    if not query or len(query) > 500:
        raise ValueError("Provide non-empty source text up to 500 characters.")
    normalized_scopes = [item.replace("\\", "/").strip("/") for item in (scopes or [])]
    for scope in normalized_scopes:
        if not any(scope == root or scope.startswith(root + "/") for root in MANAGED_SOURCE_ROOTS):
            raise ValueError("Search scopes must stay inside managed application source roots.")
    folded = query.casefold()
    hits = []
    for display in managed_source_paths(maint):
        if normalized_scopes and not any(
            display == scope or display.startswith(scope + "/") for scope in normalized_scopes
        ):
            continue
        source = maint.source(source_name(display))
        try:
            if source.stat().st_size > SOURCE_SEARCH_BYTES:
                continue
            lines = source.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError):
            continue
        for number, line in enumerate(lines, 1):
            if folded not in line.casefold():
                continue
            hits.append({"path": display, "line": number, "text": line.strip()[:400]})
            if len(hits) >= max(1, min(limit, 200)):
                return hits
    return hits


def journal(settings):
    from repair_supervisor import RepairJournal

    return RepairJournal(Path(__file__).resolve().parents[2], settings.directory)


def repair_record(settings, workspace, identifier: str, *alternate_workspaces) -> dict:
    from repair_supervisor import RepairError

    try:
        record = journal(settings).record(identifier)
    except RepairError as error:
        raise UserError("后端修订记录不存在或不可读", "repair_not_found", 404) from error
    allowed = {str(item.path) for item in (workspace, *alternate_workspaces) if item.path}
    if record["workspace_path"] not in allowed:
        raise UserError("后端修订属于其他项目", "repair_wrong_project", 409)
    return record


def draft_text(raw: bytes | None) -> str:
    """Drafts always use LF so exact-match edits written with ``\\n`` apply to CRLF checkouts."""
    return (raw or b"").decode("utf-8").replace("\r\n", "\n")


def checkout_bytes(before: bytes | None, source: str) -> bytes:
    """Restore the checkout's dominant line ending, so a repair never rewrites every line."""
    text = source.replace("\r\n", "\n")
    if before is not None and before.count(b"\r\n") * 2 > before.count(b"\n"):
        text = text.replace("\n", "\r\n")
    return text.encode("utf-8")


def unified_patch(path: str, before: bytes | None, after: bytes | None) -> str:
    def lines(value: bytes | None) -> list[str]:
        return value.decode("utf-8-sig").replace("\r\n", "\n").splitlines(keepends=True) if value is not None else []

    display = display_name(path)
    old_name = f"a/{display}" if before is not None else "/dev/null"
    new_name = f"b/{display}" if after is not None else "/dev/null"
    patch = difflib.unified_diff(lines(before), lines(after), fromfile=old_name, tofile=new_name)
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in patch)


def repair_status(settings, workspace, identifier: str, path: str | None = None) -> RepairStatus:
    record = repair_record(settings, workspace, identifier)
    source_paths = [display_name(item["path"]) for item in record["files"]]
    patch = None
    if path is not None:
        if path not in source_paths:
            raise UserError("该文件不属于此次修订", "repair_source_missing", 404)
        source = source_name(path)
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
    def list_application_sources(
        ctx: RunContext[AgentDependencies], path: str = "", offset: int = 0,
    ) -> dict:
        """List managed application source roots or one directory. This reads the checkout without
        copying it into code_workspace. Use returned exact paths instead of guessing modules."""
        bind(ctx)
        try:
            return list_managed_sources(journal(settings), path, offset)
        except (OSError, ValueError) as error:
            raise ModelRetry(str(error)) from error

    @tools.tool
    def find_application_sources(
        ctx: RunContext[AgentDependencies], pattern: str, limit: int = 100,
    ) -> dict:
        """Find managed application source paths with a glob such as **/dataset.py or *ModelOps*.vue.
        Returns exact paths accepted by open_backend_source."""
        bind(ctx)
        try:
            matches = find_managed_sources(journal(settings), pattern, limit)
        except (OSError, ValueError) as error:
            raise ModelRetry(str(error)) from error
        return {"matches": matches, "truncated": len(matches) >= max(1, min(limit, 200))}

    @tools.tool
    def search_application_source(
        ctx: RunContext[AgentDependencies], query: str,
        paths: SourceScopes | None = None, limit: int = 50,
    ) -> dict:
        """Search literal text in managed application sources and return exact path, line and preview.
        Optionally restrict paths to source roots, directories or files returned by the discovery tools."""
        bind(ctx)
        try:
            hits = search_managed_sources(journal(settings), query, paths, limit)
        except (OSError, ValueError) as error:
            raise ModelRetry(str(error)) from error
        return {"hits": hits, "truncated": len(hits) >= max(1, min(limit, 200))}

    @tools.tool
    def open_backend_source(ctx: RunContext[AgentDependencies], path: str, create: bool = False) -> dict:
        """Open managed application source as a session draft. Supported roots are backend/app,
        backend/tests, apps/desktop/src, apps/desktop/electron and resources/agent-skills. The
        independent repair supervisor/launcher and repository control files are intentionally immutable.
        To add a file, set create=true for an absent filename in an existing directory. Edit the
        returned draft via code_workspace."""
        workspace, session = bind(ctx)
        name = source_name(path)
        location = display_name(name)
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
                text = draft_text(raw)
                if existing.is_file() and location in metadata:
                    draft = store.get(location)
                    unchanged = draft.source.replace("\r\n", "\n") == text
                    lf = draft.source.replace("\r\n", "\n")
                    # A draft nobody edited simply follows the newer checkout.
                    pristine = metadata[location] in {
                        digest(draft.source.encode("utf-8")), digest(lf.encode("utf-8")),
                        digest(lf.replace("\n", "\r\n").encode("utf-8")),
                    }
                    if metadata[location] != digest(raw) and not unchanged and not pristine:
                        raise RepairError("The source was edited after this draft was opened. Preserve and reconcile the draft.")
                    if (unchanged or pristine) and draft.source != text:
                        # Drafts opened before LF normalization still carry CRLF line endings.
                        store.write_bytes(existing, text.encode("utf-8"))
                        draft = store.get(location)
                elif existing.is_file() and store.get(location).source.replace("\r\n", "\n") == text:
                    store.write_bytes(existing, text.encode("utf-8"))
                    draft = store.get(location)
                else:
                    draft = store.seed(location, text)
                metadata[location] = digest(raw)
                write_json(bases, metadata)
        except (RepairError, OSError, ValueError, UserError) as error:
            raise ModelRetry(str(error)) from error
        # Opening is not a change: the tool row records it, and no empty diff card is shown.
        return {"draft_path": location, "content_hash": draft.content_hash,
                "base_exists": raw is not None, "diagnostics": draft.diagnostics}

    def stage(ctx: RunContext[AgentDependencies], changes: dict,
              tests: list[str], reason: str, rollback_of: str | None = None) -> dict:
        workspace, session = bind(ctx)
        maint = journal(settings)
        if any(maint.record(item)["state"] in {"queued", "applying"} for item in maint.ids()):
            raise ModelRetry("已有应用修订正在等待或应用，请先查询其状态")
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
            publish_change(ctx, display_name(path), diff="" if truncated else diff, truncated=truncated,
                           editable=False, repair_id=identifier, repair_state="queued")
        print(f"YZPT_MAINTENANCE_REQUEST={identifier}", flush=True)
        return {"repair_id": identifier, "state": record["state"],
                "paths": [display_name(path) for path in changes],
                "next_step": "Finish this turn. The supervisor will check for idle work, verify and restart."}

    @tools.tool(sequential=True)
    def stage_backend_repair(
        ctx: RunContext[AgentDependencies],
        files: Annotated[list[DraftRevision], Field(min_length=1, max_length=32)],
        reason: Annotated[str, Field(min_length=1, max_length=300)],
        tests: TestSelectors | None = None,
    ) -> dict:
        """Queue reviewed drafts for a supervised application repair. Pass current hashes and relevant
        backend pytest selectors. Python syntax and source revisions are checked first; desktop source
        is typechecked automatically without a Vue build. Exit the turn and check status after reconnecting."""
        workspace, session = bind(ctx)
        maint = journal(settings)
        with ctx.deps.workspace.lock:
            bases = opened_sources(workspace, session)
            metadata = json.loads(bases.read_text(encoding="utf-8")) if bases.exists() else {}
            changes: dict[str, tuple[bytes | None, bytes | None]] = {}
            for file in files:
                name = source_name(file.path)
                path = display_name(name)
                if path not in metadata or name in changes or not file.expected_hash:
                    raise ModelRetry("请传入 open_backend_source 打开的唯一草稿路径及最新内容哈希")
                try:
                    before = maint.read(maint.source(name))
                except RepairError as error:
                    raise ModelRetry(str(error)) from error
                if digest(before) != metadata[path]:
                    raise ModelRetry(f"源码已被其他操作修改（{path}），请核对变更后重新准备草稿")
                source = read_code_draft(ctx.deps, path, file.expected_hash)
                changes[name] = before, checkout_bytes(before, source)
            return stage(ctx, changes, tests or [], reason)

    @tools.tool
    def read_backend_repair(ctx: RunContext[AgentDependencies], repair_id: str) -> dict:
        """Read the actual application, restart, or rollback status after the service is available."""
        bind(ctx)
        record = repair_record(settings, ctx.deps.workspace, repair_id)
        return {"state": record["state"], "message": record["message"],
                "paths": [display_name(item["path"]) for item in record["files"]]}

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
        """Show the Git baseline diff of explicitly named managed application files. It does not modify them."""
        bind(ctx)
        maint = journal(settings)
        shown = []
        for item in dict.fromkeys(paths):
            name = source_name(item)
            try:
                source = maint.source(name)
                display = display_name(name)
                result = subprocess.run(
                    ["git", "diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", display],
                    cwd=maint.root, capture_output=True, timeout=10, check=True,
                )
            except (RepairError, OSError, subprocess.SubprocessError) as error:
                raise ModelRetry("无法读取指定文件的 Git 修改差异") from error
            if result.stdout:
                path = source.relative_to(maint.root).as_posix()
                publish_change(ctx, path, diff=result.stdout.decode("utf-8", errors="replace"), editable=False)
                shown.append(path)
        return {"shown": shown}

    return tools
