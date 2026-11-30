"""Agent tools for staged maintenance of application source code."""

from __future__ import annotations

import difflib
import fnmatch
import hashlib
import json
import os
import re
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
backend_maintenance is Harness self-evolution (Harness 自进化): the application changes its own source
under an independent supervisor. Use it for a user-authorized application source change or to close a
reproducible capability gap that blocks the user's active task. Call it "Harness 自进化" (short: 自进化)
when talking to the user, never 应用修订 or 后端修复. A tool that belongs to another Agent by design,
such as CV training in 模型工坊, is not a gap: route the user there instead. For a multi-file change,
read the application-revision Skill first. Every staged attempt costs the user a restart, so verify
before staging:
1. Locate code with list_application_sources, find_application_sources and search_application_source;
   never guess paths. Read code you will not change with read_application_source (no draft).
2. Open only the files you will change with open_backend_source, then load code_workspace and edit
   the returned draft_path. code_workspace cannot see files that were not opened.
3. Keep the change small and reusable, with a targeted test in backend/tests.
4. Run check_backend_repair with the draft hashes and pytest selectors such as
   tests/test_modelops.py::test_name. It runs the supervisor's own checks (tests, plus the desktop
   typecheck when desktop source changed) on a disposable copy. Fix every failure and check again.
5. stage_backend_repair with the same hashes and selectors, then finish the turn. The supervisor
   applies, verifies, restarts and resumes you; describe the self-evolution as queued until then.
6. After the resume, read_backend_repair. applied: re-inspect the task and retry the blocked
   operation; the business task is the completion condition. rolled_back or rejected: its message
   holds the failing check output; fix the cause and check before staging again. Never resubmit an
   unchanged self-evolution.
If staging reports that the checkout changed, call open_backend_source(path, rebase=true) for each
named file, resolve any conflict markers, check and stage again.
Do not write application source or restart the application via execute_native, shell scripts, or
worker Jobs, and never build Vue for verification. To revert an applied change use
queue_backend_rollback. show_backend_diff returns the checkout's actual Git diff of named files.
"""
REPAIR_UNAVAILABLE_GUIDE = """
code_workspace works on conversation drafts. It does not edit the application checkout.
When backend_maintenance is unavailable, explain that Harness 自进化 (managed application source
editing) requires the current Electron development supervisor. Do not use execute_native or a worker Job to bypass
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
    message: str = ""
    restart_scope: Literal["backend", "application"] = "backend"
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
    maint, query: str, scopes: list[str] | None = None, limit: int = 50, regex: bool = False,
) -> list[dict]:
    if not regex:
        query = query.strip()
    if not query or len(query) > 500:
        raise ValueError("Provide non-empty source text up to 500 characters.")
    normalized_scopes = [item.replace("\\", "/").strip("/") for item in (scopes or [])]
    for scope in normalized_scopes:
        if not any(scope == root or scope.startswith(root + "/") for root in MANAGED_SOURCE_ROOTS):
            raise ValueError("Search scopes must stay inside managed application source roots.")
    if regex:
        try:
            pattern = re.compile(query, re.IGNORECASE)
        except (re.error, OverflowError) as error:
            raise ValueError(f"Invalid regular expression: {error}") from error
        matches = pattern.search
    else:
        folded = query.casefold()

        def matches(line: str):
            return folded in line.casefold()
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
            if not matches(line):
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
        raise UserError("自进化记录不存在或不可读", "repair_not_found", 404) from error
    allowed = {str(item.path) for item in (workspace, *alternate_workspaces) if item.path}
    if record["workspace_path"] not in allowed:
        raise UserError("该自进化属于其他项目", "repair_wrong_project", 409)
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


CONFLICT_MARKER = re.compile(rb"^(?:<<<<<<< draft|>>>>>>> checkout)\r?$", re.MULTILINE)
READ_LINES = 400


def merge_draft(draft: str, base: str, checkout: str) -> tuple[str, int]:
    """Three-way merge a draft onto a newer checkout; returns the text and its conflict count."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="yzpt-rebase-") as folder:
        paths = []
        for name, text in (("draft", draft), ("base", base), ("checkout", checkout)):
            path = Path(folder) / name
            path.write_bytes(text.encode("utf-8"))
            paths.append(str(path))
        result = subprocess.run(
            ["git", "merge-file", "-p", "-L", "draft", "-L", "opened", "-L", "checkout", *paths],
            capture_output=True, timeout=20, check=False,
        )
    if not 0 <= result.returncode < 128:
        raise ValueError("git merge-file could not merge the draft: "
                         + result.stderr.decode("utf-8", errors="replace")[-500:])
    return result.stdout.decode("utf-8"), result.returncode


def numbered_source(display: str, raw: bytes, offset: int, limit: int) -> str:
    lines = raw.decode("utf-8-sig").replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    offset = max(offset, 0)
    page = lines[offset:offset + max(1, min(limit, READ_LINES))]
    body = "\n".join(f"{offset + index + 1:>6}\t{line[:500]}" for index, line in enumerate(page))
    rest = len(lines) - offset - len(page)
    tail = f"\n[... {rest} more lines; next offset {offset + len(page)}]" if rest > 0 else ""
    return f"[{display} | checkout | {len(lines)} lines]\n{body}{tail}"


def repair_status(settings, workspace, identifier: str, path: str | None = None) -> RepairStatus:
    record = repair_record(settings, workspace, identifier)
    source_paths = [display_name(item["path"]) for item in record["files"]]
    patch = None
    if path is not None:
        if path not in source_paths:
            raise UserError("该文件不属于此次自进化", "repair_source_missing", 404)
        source = source_name(path)
        before, after = journal(settings).versions(record)[source]
        patch = unified_patch(source, before, after)
    return RepairStatus(state=record["state"], paths=source_paths, message=record.get("message") or "",
                        restart_scope=record.get("restart_scope", "backend"), diff=patch)


def repair_tools(settings, publish: Callable[[str, dict], None]) -> FunctionToolset:
    from repair_supervisor import RepairError, confined, digest, write_bytes, write_json

    tools = FunctionToolset[AgentDependencies](max_retries=2)

    def bind(ctx: RunContext[AgentDependencies]) -> tuple[str, str]:
        ctx.deps.check_binding()
        if not repair_enabled() or ctx.deps.read_only or not ctx.deps.conversation_id:
            raise ModelRetry("当前后端没有可用的自进化监督器或运行处于只读模式")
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

    def base_blob(value: str) -> Path:
        """Content-addressed copy of a checkout version a draft was opened from (for rebasing)."""
        folder = confined(journal(settings).directory, "draft-bases/blobs")
        folder.mkdir(parents=True, exist_ok=True)
        return confined(folder, value)

    def remember_base(raw: bytes | None) -> None:
        if raw is not None and not (blob := base_blob(digest(raw))).is_file():
            write_bytes(blob, raw)

    def collect(ctx: RunContext[AgentDependencies], files: list[DraftRevision]) -> dict:
        """Drafts as supervisor changes; every file whose checkout moved is reported at once."""
        workspace, session = bind(ctx)
        maint = journal(settings)
        bases = opened_sources(workspace, session)
        metadata = json.loads(bases.read_text(encoding="utf-8")) if bases.exists() else {}
        changes: dict[str, tuple[bytes | None, bytes | None]] = {}
        moved = []
        for file in files:
            name = source_name(file.path)
            path = display_name(name)
            if path not in metadata or name in changes or not file.expected_hash:
                raise ModelRetry("请传入 open_backend_source 打开的唯一草稿路径及最新内容哈希")
            try:
                before = maint.read(maint.source(name))
                if digest(before) != metadata[path]:
                    moved.append(path)
                    continue
                source = read_code_draft(ctx.deps, path, file.expected_hash)
            except RepairError as error:
                raise ModelRetry(str(error)) from error
            except UserError as error:
                raise ModelRetry(f"{path}: {error.title}") from error
            after = checkout_bytes(before, source)
            if CONFLICT_MARKER.search(after):
                raise ModelRetry(f"{path} still contains rebase conflict markers; resolve them first")
            changes[name] = before, after
        if moved:
            raise ModelRetry(
                f"源码已被其他操作修改（{'、'.join(moved)}）。对每个文件调用 "
                "open_backend_source(path, rebase=true) 把草稿合并到最新源码，再检查并重新暂存")
        return changes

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
        paths: SourceScopes | None = None, limit: int = 50, regex: bool = False,
    ) -> dict:
        """Search managed application sources and return exact path, line and preview. The query is
        case-insensitive literal text; set regex=true for a Python regular expression such as
        ^def (add|list)\\(. Optionally restrict paths to source roots, directories or files returned by
        the discovery tools. This reads the checkout, including files not opened as drafts."""
        bind(ctx)
        try:
            hits = search_managed_sources(journal(settings), query, paths, limit, regex)
        except (OSError, ValueError) as error:
            raise ModelRetry(str(error)) from error
        return {"hits": hits, "truncated": len(hits) >= max(1, min(limit, 200))}

    @tools.tool
    def read_application_source(
        ctx: RunContext[AgentDependencies], path: str, offset: int = 0, limit: int = 200,
    ) -> str:
        """Read a managed application source file from the checkout with line numbers, without
        opening a draft. Use it for code you will not change, and to see the current checkout
        version of a file whose draft is open. offset is a zero-based line index; limit <= 400."""
        bind(ctx)
        maint = journal(settings)
        name = source_name(path)
        try:
            raw = maint.read(maint.source(name))
            if raw is None:
                raise RepairError(f"{display_name(name)} does not exist; use find_application_sources.")
            return numbered_source(display_name(name), raw, offset, limit)
        except (RepairError, OSError, UnicodeError) as error:
            raise ModelRetry(str(error)) from error

    @tools.tool
    def open_backend_source(ctx: RunContext[AgentDependencies], path: str, create: bool = False,
                            rebase: bool = False) -> dict:
        """Open managed application source as a session draft. Supported roots are backend/app,
        backend/tests, apps/desktop/src, apps/desktop/electron and resources/agent-skills. The
        independent repair supervisor/launcher and repository control files are intentionally immutable.
        To add a file, set create=true for an absent filename in an existing directory. Edit the
        returned draft via code_workspace. Open only files you will change. When the checkout changed
        after the draft was opened, rebase=true merges the draft onto the current checkout; resolve any
        reported conflict markers before checking or staging."""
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
                conflicts: int | None = None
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
                        if not rebase:
                            raise RepairError(
                                "The source was edited after this draft was opened. Call "
                                "open_backend_source with rebase=true to merge the draft onto it.")
                        blob = base_blob(metadata[location]) if metadata[location] else None
                        if raw is None or blob is None or not blob.is_file():
                            raise RepairError(
                                "The version this draft was opened from is not recorded. Read the "
                                "checkout with read_application_source, trash the draft, reopen the "
                                "source and re-apply the edit.")
                        merged, conflicts = merge_draft(lf, draft_text(blob.read_bytes()), text)
                        store.write_bytes(existing, merged.encode("utf-8"))
                        draft = store.get(location)
                    elif (unchanged or pristine) and draft.source != text:
                        # Drafts opened before LF normalization still carry CRLF line endings.
                        store.write_bytes(existing, text.encode("utf-8"))
                        draft = store.get(location)
                elif existing.is_file() and store.get(location).source.replace("\r\n", "\n") == text:
                    store.write_bytes(existing, text.encode("utf-8"))
                    draft = store.get(location)
                else:
                    draft = store.seed(location, text)
                metadata[location] = digest(raw)
                remember_base(raw)
                write_json(bases, metadata)
        except (RepairError, OSError, ValueError, UserError, subprocess.SubprocessError) as error:
            raise ModelRetry(str(error)) from error
        # Opening is not a change: the tool row records it, and no empty diff card is shown.
        result = {"draft_path": location, "content_hash": draft.content_hash,
                  "base_exists": raw is not None, "diagnostics": draft.diagnostics}
        if conflicts is not None:
            marked = [number for number, line in enumerate(draft.source.split("\n"), 1)
                      if line.startswith(("<<<<<<< draft", ">>>>>>> checkout"))]
            result |= {"rebased": True, "conflicts": conflicts, "conflict_lines": marked[:40]}
        return result

    def stage(ctx: RunContext[AgentDependencies], changes: dict,
              tests: list[str], reason: str, rollback_of: str | None = None) -> dict:
        workspace, session = bind(ctx)
        maint = journal(settings)
        if any(maint.record(item)["state"] in {"queued", "applying"} for item in maint.ids()):
            raise ModelRetry("已有 Harness 自进化正在等待或执行，请先查询其状态")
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
        """Queue reviewed drafts as a supervised Harness self-evolution. Pass current hashes (the
        12-character hash shown by code tools is enough) and relevant backend pytest selectors, e.g.
        tests/test_modelops.py or tests/test_modelops.py::test_name; a test file staged in this change
        may be selected. Run check_backend_repair first. Python syntax and source revisions are
        checked; desktop source is typechecked automatically without a Vue build. The user sees apply,
        check and restart progress. Exit the turn and check status after reconnecting."""
        with ctx.deps.workspace.lock:
            return stage(ctx, collect(ctx, files), tests or [], reason)

    @tools.tool(sequential=True)
    def check_backend_repair(
        ctx: RunContext[AgentDependencies],
        files: Annotated[list[DraftRevision], Field(min_length=1, max_length=32)],
        tests: TestSelectors | None = None,
    ) -> dict:
        """Run the supervisor's own checks on drafts before staging: the given backend pytest
        selectors, plus the desktop typecheck when desktop source is included. They run on a
        disposable copy of the checkout with the drafts applied (up to a few minutes); nothing is
        applied and nothing restarts. Fix every failure and check again, then stage the same
        hashes and selectors."""
        from .repair_preflight import OverlayError, run_checks

        with ctx.deps.workspace.lock:
            changes = collect(ctx, files)
        maint = journal(settings)
        try:
            selectors = maint.tests(tests or [], {name for name, (_, after) in changes.items()
                                                  if after is not None})
            for name, (_, after) in changes.items():
                if after is not None:
                    maint.validate_source(name, after)
        except SyntaxError as error:
            return {"passed": False, "checks": [{
                "label": "Python syntax", "passed": False,
                "output": f"{error.filename}:{error.lineno}:{error.offset} {error.msg}"}]}
        except (RepairError, ValueError) as error:
            raise ModelRetry(str(error)) from error
        try:
            result = run_checks(maint, {display_name(name): after for name, (_, after) in changes.items()},
                                selectors)
        except (OverlayError, OSError) as error:
            raise ModelRetry(f"无法准备预检副本：{error}") from error
        result["next_step"] = ("Stage these exact hashes with the same tests." if result["passed"]
                               else "Fix the drafts and run check_backend_repair again before staging.")
        if not selectors:
            result["note"] = (result.get("note", "") + " No pytest selector was given: add a targeted "
                              "test for backend behaviour.").strip()
        return result

    @tools.tool
    def read_backend_repair(ctx: RunContext[AgentDependencies], repair_id: str) -> dict:
        """Read a Harness self-evolution's actual apply, restart or rollback status after the service is
        available."""
        bind(ctx)
        record = repair_record(settings, ctx.deps.workspace, repair_id)
        return {"state": record["state"], "message": record["message"],
                "restart_scope": record.get("restart_scope", "backend"),
                "paths": [display_name(item["path"]) for item in record["files"]]}

    @tools.tool(sequential=True)
    def queue_backend_rollback(ctx: RunContext[AgentDependencies], repair_id: str,
                               reason: Annotated[str, Field(min_length=1, max_length=300)]) -> dict:
        """Revert an applied Harness self-evolution and restart via the same supervisor. Reject any
        diverged files."""
        bind(ctx)
        maint = journal(settings)
        with ctx.deps.workspace.lock:
            record = repair_record(settings, ctx.deps.workspace, repair_id)
            if record["state"] != "applied":
                raise ModelRetry("仅可撤回已生效的自进化")
            changes = {path: (after, before) for path, (before, after) in maint.versions(record).items()}
            return stage(ctx, changes, [], reason, rollback_of=repair_id)

    @tools.tool
    def show_backend_diff(ctx: RunContext[AgentDependencies], paths: SourcePaths) -> dict:
        """Show the Git baseline diff of explicitly named managed application files and return its
        text. It does not modify them."""
        bind(ctx)
        maint = journal(settings)
        shown = []
        diffs: dict[str, str] = {}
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
                text = result.stdout.decode("utf-8", errors="replace")
                publish_change(ctx, path, diff=text, editable=False)
                shown.append(path)
                lines = text.splitlines()
                diffs[path] = "\n".join(lines[:PREVIEW_LINES]) + (
                    f"\n[... {len(lines) - PREVIEW_LINES} more diff lines]" if len(lines) > PREVIEW_LINES else "")
        return {"shown": shown, "diffs": diffs, "unchanged": [
            display_name(source_name(item)) for item in dict.fromkeys(paths)
            if display_name(source_name(item)) not in shown]}

    return tools
