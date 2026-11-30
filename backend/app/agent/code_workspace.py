"""Native Windows storage for the official Harness tools and the Agentic draft editor."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.capabilities import Hooks
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.toolsets import CombinedToolset, FunctionToolset
from pydantic_ai.workspaces import FileEntry, WorkspaceReadOnlyError, WorkspaceRef
from pydantic_ai_harness.filesystem import FileChangeRequestedEvent, FileSystem

from ..capabilities.context import AgentDependencies
from ..core import UserError, inside, uid
from ..db import Workspace
from .private_paths import CODE_DRAFT_DIRECTORY, is_private_agent_path

CODE_ACTIVITY = "yzpt.code_change"
CODE_TOOLS = ("read_file", "write_file", "edit_file", "find_files", "search_files",
              "list_directory", "create_directory", "file_info")
MUTATING_TOOLS = {"write_file", "edit_file", "create_directory"}
VIRTUAL_ROOT = PurePosixPath("/drafts")
TEMP_PREFIX = ".yzpt-draft-"
HARNESS_HASH_LENGTH = 12
DRAFT_HASH = Annotated[str, Field(pattern=r"^(?:[a-f0-9]{12}|[a-f0-9]{64})$")]
INVALID_COMPONENT = re.compile(r'[<>:"\\|?*\x00-\x1f]')
DRAFT_LOOKUP_TOOLS = ("code_read_file", "code_search_files", "code_find_files", "code_list_directory",
                      "code_file_info")
EMPTY_DRAFT_RESULTS = ("No matches found", "No files found", "Path not found", "File not found")
APPLICATION_SOURCE_PREFIXES = ("backend/", "apps/desktop/", "resources/agent-skills/")


def _draft_relative(path: str) -> str:
    normalized = path.replace("\\", "/")
    for prefix in (f"{VIRTUAL_ROOT}/", "./"):
        normalized = normalized.removeprefix(prefix)
    return normalized.strip("/")


def _missing_draft(deps: AgentDependencies, path: object) -> bool:
    """True for an application source path that this conversation has not opened as a draft."""
    if not isinstance(path, str):
        return False
    relative = _draft_relative(path)
    if not relative.startswith(APPLICATION_SOURCE_PREFIXES):
        return False
    try:
        return not _drafts(deps).resolve(relative, directory=True).exists()
    except (UserError, OSError):
        return False


def unopened_draft_hint(path: str) -> str:
    return (f"{_draft_relative(path)} is not open in this conversation's code drafts, so code_workspace "
            "cannot see it. Read the checkout with read_application_source or search it with "
            "search_application_source (literal or regex=true); open the exact file with "
            "open_backend_source only when you will edit it.")


class CodeDiagnostic(BaseModel):
    line: int
    column: int
    message: str
    code: str


class CodeDraft(BaseModel):
    path: str
    source: str
    content_hash: str
    diagnostics: list[CodeDiagnostic]


class CodeDraftUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    source: str
    expected_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


def code_diagnostics(path: str, source: str) -> list[CodeDiagnostic]:
    suffix = PurePosixPath(path).suffix.casefold()
    if suffix == ".py":
        try:
            compile(source.encode("utf-8"), path, "exec", dont_inherit=True)
        except SyntaxError as error:
            return [CodeDiagnostic(line=max(1, error.lineno or 1), column=max(1, error.offset or 1),
                                   message=error.msg, code="python_syntax")]
        except (ValueError, RecursionError):
            return [CodeDiagnostic(line=1, column=1, message="Python 源码超出解析范围", code="python_syntax")]
    if suffix == ".json":
        try:
            json.loads(source)
        except json.JSONDecodeError as error:
            return [CodeDiagnostic(line=error.lineno, column=error.colno,
                                   message=error.msg, code="json_syntax")]
        except (ValueError, RecursionError):
            return [CodeDiagnostic(line=1, column=1, message="JSON 数据超出解析范围", code="json_syntax")]
    return []


def _permitted_component(component: str) -> bool:
    name = component.casefold()
    return (component not in {".", ".."} and not component.endswith((".", " "))
            and not INVALID_COMPONENT.search(component) and not PureWindowsPath(component).is_reserved()
            and not is_private_agent_path(Path(component))
            and name not in {".git", ".env", ".pydantic-ai-harness"}
            and not name.startswith((".env.", "secrets", TEMP_PREFIX))
            and not name.endswith((".key", ".pem")))


class CodeDraftStore:
    def __init__(self, workspace: Workspace, conversation_id: str):
        self.workspace = workspace
        self.conversation_id = conversation_id
        self._scope = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()

    def root(self) -> Path:
        project = self.workspace.require().resolve()
        relative = f"{CODE_DRAFT_DIRECTORY}/{self._scope}"
        resolved = inside(project, relative)
        if resolved != project / relative:
            raise UserError("草稿目录不能是文件链接", "invalid_code_draft_path", 403)
        return resolved

    def resolve(self, path: str, *, directory: bool = False) -> Path:
        reference = PurePosixPath(path)
        parts = reference.parts
        if (reference.is_absolute() or (not parts and (path != "." or not directory))
                or not all(_permitted_component(part) for part in parts)):
            raise UserError("请使用代码工作区内的相对文件路径", "invalid_code_draft_path", 403)
        root = self.root()
        # Recheck both the written name and the target. Draft files do not need links.
        target = root.joinpath(*parts)
        if inside(root, path) != target or target.is_symlink():
            raise UserError("草稿文件不能是文件链接", "invalid_code_draft_path", 403)
        if target.is_file() and target.stat().st_nlink > 1:
            raise UserError("草稿文件不能是硬链接", "invalid_code_draft_path", 403)
        return target

    @staticmethod
    def read_bytes(target: Path) -> bytes:
        if not target.is_file():
            raise FileNotFoundError(target.name)
        return target.read_bytes()

    def _read_existing(self, target: Path) -> bytes:
        try:
            return self.read_bytes(target)
        except FileNotFoundError as error:
            raise UserError("代码草稿不存在", "code_draft_not_found", 404) from error

    @staticmethod
    def write_bytes(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=TEMP_PREFIX, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def draft(self, path: str, data: bytes) -> CodeDraft:
        try:
            source = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise UserError("草稿需要使用 UTF-8 文本", "invalid_code_draft_encoding", 422) from error
        return CodeDraft(path=path, source=source, content_hash=hashlib.sha256(data).hexdigest(),
                         diagnostics=code_diagnostics(path, source))

    def get(self, path: str) -> CodeDraft:
        with self.workspace.lock:
            data = self._read_existing(self.resolve(path))
        return self.draft(PurePosixPath(path).as_posix(), data)

    def update(self, body: CodeDraftUpdate) -> CodeDraft:
        data = body.source.encode("utf-8")
        with self.workspace.lock:
            target = self.resolve(body.path)
            if not target.is_file() or hashlib.sha256(self.read_bytes(target)).hexdigest() != body.expected_hash:
                raise UserError("代码草稿已更新，请重新加载后再保存", "code_draft_conflict", 409)
            self.write_bytes(target, data)
        return self.draft(PurePosixPath(body.path).as_posix(), data)

    def seed(self, path: str, source: str) -> CodeDraft:
        data = source.encode("utf-8")
        with self.workspace.lock:
            target = self.resolve(path)
            if target.exists():
                if self.read_bytes(target) != data:
                    raise UserError("同名草稿已存在，请先读取草稿或另选文件名", "code_draft_conflict", 409)
            else:
                self.write_bytes(target, data)
        return self.draft(PurePosixPath(path).as_posix(), data)

    def transfer(self, path: str, destination: str, expected_hash: str, *, move: bool) -> CodeDraft:
        with self.workspace.lock:
            source, target = self.resolve(path), self.resolve(destination)
            data = self._read_existing(source)
            draft = self.draft(PurePosixPath(destination).as_posix(), data)
            if not _matching_hash(draft, expected_hash):
                raise UserError("代码草稿已更新，请重新读取再操作", "code_draft_conflict", 409)
            case_rename = move and source == target and source.name != target.name
            if target.exists() and not case_rename:
                raise UserError("目标草稿已存在，请选择新路径", "code_draft_destination_exists", 409)
            if move:
                target.parent.mkdir(parents=True, exist_ok=True)
                source.rename(target)
            else:
                self.write_bytes(target, data)
            return draft

    def delete(self, path: str, expected_hash: str, mode: Literal["trash", "permanent"]) -> CodeDraft:
        from ..capabilities.file_removal import remove_regular_file

        with self.workspace.lock:
            target = self.resolve(path)
            draft = self.draft(PurePosixPath(path).as_posix(), self._read_existing(target))
            if not _matching_hash(draft, expected_hash):
                raise UserError("代码草稿已更新，请重新读取再删除", "code_draft_conflict", 409)
            remove_regular_file(target, mode)
            return draft


def _drafts(deps: AgentDependencies) -> CodeDraftStore:
    deps.check_binding()
    if not deps.conversation_id:
        raise UserError("当前运行没有代码草稿会话", "code_draft_session_missing", 409)
    return CodeDraftStore(deps.workspace, deps.conversation_id)


def _get_draft(deps: AgentDependencies, path: str) -> CodeDraft:
    with deps.workspace.lock:
        return _drafts(deps).get(path)


def _matching_hash(draft: CodeDraft, expected: str) -> bool:
    return expected in {draft.content_hash, draft.content_hash[:HARNESS_HASH_LENGTH]}


def read_code_draft(deps: AgentDependencies, path: str, expected_hash: str | None = None) -> str:
    draft = _get_draft(deps, path)
    if expected_hash is not None and not _matching_hash(draft, expected_hash):
        raise UserError("代码草稿已更新，请重新读取再验证", "code_draft_conflict", 409)
    return draft.source


def seed_code_draft(deps: AgentDependencies, path: str, source: str) -> CodeDraft:
    if deps.read_only:
        raise UserError("只读模式无法创建代码草稿", "code_draft_read_only", 403)
    with deps.workspace.lock:
        return _drafts(deps).seed(path, source)


class NativeCodeWorkspace:
    """Expose conversation drafts to Harness through its POSIX workspace protocol."""

    def __init__(self, deps: AgentDependencies):
        self.deps = deps
        self.store = _drafts(deps)
        self._ref = WorkspaceRef(provider="yzpt-code-drafts", id=self.store.conversation_id)

    @property
    def ref(self) -> WorkspaceRef:
        return self._ref

    async def working_dir(self) -> str:
        return str(VIRTUAL_ROOT)

    def _target(self, path: str) -> Path:
        with self.deps.workspace.lock:
            self.deps.check_binding()
            try:
                relative = PurePosixPath(path).relative_to(VIRTUAL_ROOT).as_posix()
                return self.store.resolve(relative, directory=True)
            except (ValueError, UserError) as error:
                raise PermissionError("Use a relative path in this conversation's code drafts.") from error

    async def read_bytes(self, path: str) -> bytes:
        return self.store.read_bytes(self._target(path))

    async def write_bytes(self, path: str, data: bytes) -> None:
        if self.deps.read_only:
            raise WorkspaceReadOnlyError("Code drafts are read-only in this run")
        with self.deps.workspace.lock:
            self.store.write_bytes(self._target(path), data)

    async def stat(self, path: str) -> FileEntry:
        target = self._target(path)
        if PurePosixPath(path) == VIRTUAL_ROOT and not target.exists():
            return FileEntry(name=VIRTUAL_ROOT.name, path=path, is_dir=True, size=None)
        info = target.stat()
        is_directory = target.is_dir()
        return FileEntry(name=target.name, path=path, is_dir=is_directory, size=None if is_directory else info.st_size)

    async def list_dir(self, path: str) -> list[FileEntry]:
        target = self._target(path)
        if PurePosixPath(path) == VIRTUAL_ROOT and not target.exists():
            return []
        result = []
        for child in target.iterdir():
            if not _permitted_component(child.name):
                continue
            try:
                result.append(await self.stat(str(PurePosixPath(path) / child.name)))
            except (FileNotFoundError, PermissionError):
                continue
        return result

    async def make_dir(self, path: str) -> None:
        if self.deps.read_only:
            raise WorkspaceReadOnlyError("Code drafts are read-only in this run")
        with self.deps.workspace.lock:
            self._target(path).mkdir(parents=True, exist_ok=True)

    async def remove(self, path: str) -> None:
        raise WorkspaceReadOnlyError("Code drafts cannot be removed through the file tools")

    async def exists(self, path: str) -> bool:
        target = self._target(path)
        return PurePosixPath(path) == VIRTUAL_ROOT or target.exists()

    async def realpath(self, path: str) -> str:
        self._target(path)
        return PurePosixPath(path).as_posix()


def code_filesystem() -> FileSystem[AgentDependencies]:
    # Keep the paging hint inside the run's ToolOutputLimits threshold.
    return FileSystem(root_dir=str(VIRTUAL_ROOT), tools=CODE_TOOLS, max_read_chars=9_000, max_retries=3)


def code_file_operations() -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies](max_retries=2)

    def transfer(ctx: RunContext[AgentDependencies], path: str, destination: str,
                 expected_hash: str, *, move: bool) -> dict:
        if ctx.deps.read_only:
            raise ModelRetry("只读模式无法移动或复制代码草稿")
        with ctx.deps.workspace.lock:
            draft = _drafts(ctx.deps).transfer(path, destination, expected_hash, move=move)
        return draft.model_dump(mode="json", exclude={"source"}) | {
            "source_path": PurePosixPath(path).as_posix(), "file_action": "move" if move else "copy",
        }

    @tools.tool(sequential=True)
    async def code_copy_file(ctx: RunContext[AgentDependencies], path: str, destination: str,
                             expected_hash: DRAFT_HASH) -> dict:
        """Copy a draft file to a new conversation-relative path without overwriting.

        Obtain the source hash with code_file_info or code_read_file first. Paths are relative
        to the draft root, including the full destination filename.
        """
        return transfer(ctx, path, destination, expected_hash, move=False)

    @tools.tool(sequential=True)
    async def code_move_file(ctx: RunContext[AgentDependencies], path: str, destination: str,
                             expected_hash: DRAFT_HASH) -> dict:
        """Move or rename a draft file within this conversation without overwriting.

        Read the source hash first and give both relative paths, including filenames. Moving
        a draft does not change any registered tool or application source.
        """
        return transfer(ctx, path, destination, expected_hash, move=True)

    @tools.tool(sequential=True)
    async def code_delete_file(ctx: RunContext[AgentDependencies], path: str, expected_hash: DRAFT_HASH,
                               mode: Literal["trash", "permanent"] = "trash") -> dict:
        """Send one draft file to the system trash using its current source hash.

        Use a conversation-relative path. Use the default trash mode for an ordinary deletion
        request; permanent mode waits for the user to confirm this file.
        """
        if ctx.deps.read_only:
            raise ModelRetry("只读模式无法删除代码草稿")
        if mode == "permanent" and not ctx.tool_call_approved:
            draft = _get_draft(ctx.deps, path)
            if not _matching_hash(draft, expected_hash):
                raise ModelRetry("代码草稿已更新，请重新读取再删除")
            raise ApprovalRequired(metadata={"action": "permanent_delete", "paths": [draft.path]})
        with ctx.deps.workspace.lock:
            draft = _drafts(ctx.deps).delete(path, expected_hash, mode)
        return {"path": draft.path, "mode": mode, "file_action": "delete",
                "content_hash": draft.content_hash, "diagnostics": [], "editable": False}

    return tools


def code_toolset(disabled: set[str], *, read_only: bool):
    toolset = code_filesystem().get_toolset()
    allowed = {f"code_{name}": name for name in CODE_TOOLS
               if f"code_{name}" not in disabled and (not read_only or name not in MUTATING_TOOLS)}
    native = toolset.filtered(lambda _ctx, tool: tool.name in allowed.values()).renamed(allowed)
    if read_only:
        return native
    operations = code_file_operations().filtered(lambda _ctx, tool: tool.name not in disabled)
    return CombinedToolset([native, operations])


def code_change_hooks(publish: Callable[[dict], None]):
    """Attach Python/JSON diagnostics and publish the official diff after a write succeeds."""
    hooks = Hooks[AgentDependencies]()
    pending: dict[str, FileChangeRequestedEvent] = {}

    async def remember(ctx: RunContext[AgentDependencies], event: FileChangeRequestedEvent) -> None:
        if event.tool_call_id and event.root_dir == str(VIRTUAL_ROOT) and event.operation in {"write", "edit"}:
            pending[event.tool_call_id] = event

    def show(payload: dict, *, operation: str, diff: str = "", truncated: bool = False) -> None:
        publish({"type": "ACTIVITY_SNAPSHOT", "activityType": CODE_ACTIVITY,
                 "messageId": "code-" + uid(), "content": payload | {
                     "operation": operation, "diff": diff, "truncated": truncated,
                 }})

    @hooks.on.before_tool_execute(tools=["code_write_file", "code_edit_file"])
    async def match_hash(ctx: RunContext[AgentDependencies], *, args: dict, **_kwargs):
        expected = args.get("expected_hash")
        if expected and len(expected) == 64:
            # The UI and script registry use full SHA-256. Harness reports a 12-character prefix.
            if _get_draft(ctx.deps, args["path"]).content_hash != expected:
                raise ModelRetry("草稿内容已更新。请重新读取文件，再使用最新的哈希和上下文修改。")
            return args | {"expected_hash": expected[:HARNESS_HASH_LENGTH]}
        return args

    @hooks.on.after_tool_execute(tools=["code_write_file", "code_edit_file"])
    async def written(ctx: RunContext[AgentDependencies], *, call, result: Any, **_kwargs):
        change = pending.pop(call.tool_call_id, None)
        if change is None or change.cancelled:
            return result
        draft = _get_draft(ctx.deps, change.path)
        payload = {
            "path": draft.path, "content_hash": draft.content_hash,
            "diagnostics": [item.model_dump() for item in draft.diagnostics],
        }
        show(payload, operation=change.operation, diff=change.diff, truncated=change.truncated)
        return payload | {"summary": result}

    @hooks.on.after_tool_execute(tools=["draft_script_tool"])
    async def created(ctx: RunContext[AgentDependencies], *, result: dict, **_kwargs):
        import difflib

        source = _get_draft(ctx.deps, result["path"]).source
        lines = source.splitlines(keepends=True)
        diff = "".join(line if line.endswith("\n") else line + "\n" for line in difflib.unified_diff(
            [], lines, fromfile="/dev/null", tofile=f"b/{result['path']}"))
        truncated = len(lines) > 400
        show(result, operation="write", diff="" if truncated else diff, truncated=truncated)
        return result

    @hooks.on.after_tool_execute(tools=["code_copy_file", "code_move_file", "code_delete_file"])
    async def changed(_ctx: RunContext[AgentDependencies], *, result: dict, **_kwargs):
        show(result, operation="write")
        return result

    @hooks.on.tool_execute(tools=list(DRAFT_LOOKUP_TOOLS))
    async def unopened(ctx: RunContext[AgentDependencies], *, args: Any, handler, **_kwargs):
        # Draft tools only see opened drafts. An empty answer for an unopened checkout file reads as
        # "the text is not in the application", so name the tools that can actually see it.
        path = args.get("path") if isinstance(args, dict) else None
        try:
            result = await handler(args)
        except Exception as error:
            if _missing_draft(ctx.deps, path):
                raise ModelRetry(unopened_draft_hint(path)) from error
            raise
        if isinstance(result, str) and result.startswith(EMPTY_DRAFT_RESULTS) and _missing_draft(ctx.deps, path):
            return f"{result}\n{unopened_draft_hint(path)}"
        return result

    def listen(agent: Agent[AgentDependencies, Any]) -> None:
        agent.on_event(FileChangeRequestedEvent)(remember)

    return hooks, listen
