from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import ValidationError

from ..core import UserError
from .artifacts import (
    ArtifactLocalFile,
    ArtifactPreview,
    ArtifactView,
    artifact_image_preview,
    artifact_preview,
    artifact_view,
    public_artifact_path,
)
from .attachments import AttachmentRegister, Attachments, AttachmentUpload, AttachmentView
from .code_workspace import CodeDraft, CodeDraftStore, CodeDraftUpdate
from .conversations import Conversations, FolderCreate, FolderView, SessionPatch
from .display import AgentDisplaySnapshot, AgentHistorySearch, display_snapshot, search_history
from .history import (
    MAX_ARCHIVE_BYTES,
    ChatHistory,
    HistoryImportResult,
    export_history,
    import_history,
)
from .library import (
    LibraryChange,
    LibraryEntry,
    LibraryMCPSave,
    LibraryScriptSave,
    LibrarySkillSave,
    LibraryView,
    ToolLibrary,
)
from .mcp import MCPConnection
from .memory import MemoryCreate, MemorySettings, MemoryUpdate, MemoryView
from .models import (
    AgentApproval,
    AgentConfigView,
    AgentContinue,
    AgentControl,
    AgentControlView,
    AgentEventView,
    AgentInput,
    AgentProfilesView,
    AgentProfilesWrite,
    AgentRunCreate,
    AgentRunView,
    AgentSessionUpdate,
    AgentSessionView,
    AgentSnapshot,
    AgentTitleResult,
)
from .openui import OpenUiAction, SurfaceStore, action_prompt
from .proposals import (
    HandoffRequest,
    HandoffView,
    PlotContext,
    ProposalAction,
    ProposalCreate,
    Proposals,
    ProposalView,
)
from .recommendations import RecommendationRequest, Recommendations
from .references import ReferenceView, search_references
from .repository import visible_runs
from .runtime import AgentRuntimeService
from .tasks import (
    LogPage,
    TaskBatchRequest,
    TaskBatchResponse,
    TaskView,
    batch_tasks,
    read_log,
    run_tasks,
)
from .tts import SpeechText, synthesize
from .web import site_icon


class BearerProtectedApp:
    """Protect a mounted MCP app; FastAPI dependency auth does not cover mounts."""

    def __init__(self, app, token: str):
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        import secrets

        from starlette.responses import JSONResponse

        if scope["type"] == "http":
            header = dict(scope.get("headers", [])).get(b"authorization", b"")
            if not secrets.compare_digest(header, ("Bearer " + self.token).encode("utf-8")):
                response = JSONResponse(
                    {"title": "访问凭据无效", "code": "unauthorized", "status": 401},
                    status_code=401,
                )
                return await response(scope, receive, send)
        return await self.app(scope, receive, send)


def agent_router(runtime: AgentRuntimeService) -> APIRouter:
    async def request_scope(request: Request, x_agent_scope: str = Header(default="")) -> None:
        # Async on purpose: the context variable must be set in the request task so that the
        # endpoint (and its worker thread) sees it.
        from starlette.concurrency import run_in_threadpool

        from .home import REQUEST_SCOPE

        normalized = "home" if x_agent_scope == "bot" else x_agent_scope
        scope = normalized if normalized in ("home", "modelops") else None
        owner_scope = getattr(runtime, "owner_scope", None)
        if scope is None and owner_scope is not None:
            # An untagged run/conversation path is routed to the runtime that holds it.
            scope = await run_in_threadpool(owner_scope, request.path_params.get("run_id"),
                                            request.path_params.get("session_id"))
        REQUEST_SCOPE.set(scope)

    router = APIRouter(prefix="/api/v1/agent", tags=["agent"], dependencies=[Depends(request_scope)])
    def proposals():
        return Proposals(runtime.ws, runtime.plots)
    # Resolved per request: the active runtime is the project's, or the home runtime when none.
    def library():
        return ToolLibrary(runtime)

    def conversations():
        return Conversations(runtime.ws)

    def surfaces():
        return SurfaceStore(runtime.repository)

    def workspace_id() -> str | None:
        if getattr(runtime, "home", False):
            return None
        return runtime.ws.binding()["workspace_id"] if runtime.ws.path else None

    def workspace_name() -> str | None:
        if getattr(runtime, "home", False) or not runtime.ws.path:
            return None
        from sqlalchemy import select

        from ..db import Entity

        with runtime.ws.session() as session:
            row = session.scalar(
                select(Entity).where(Entity.kind == "project", Entity.deleted_at.is_(None)),
            )
            return row.name if row else runtime.ws.path.name

    def cross_project_memory(all_workspaces: bool = False) -> bool:
        return bool(all_workspaces or getattr(runtime, "home", False))

    @router.post("/recommendations", response_model=Recommendations)
    async def recommend(body: RecommendationRequest):
        return await runtime.recommendations.get(body)

    @router.post("/tts", responses={200: {"content": {"application/octet-stream": {}}}})
    async def speak(body: SpeechText):
        voice = runtime.settings.read().get("deepseek_tts_voice", "stella")
        return await synthesize(runtime.config, body.text, voice if voice in ("stella", "tide") else "stella")

    @router.get("/web/icon", responses={200: {"content": {"image/png": {}, "image/svg+xml": {}}}})
    def web_icon(url: str):
        if not runtime.settings.read().get("agent_web_search", True):
            return Response(status_code=404)
        icon = site_icon(url) if len(url) <= 2048 else None
        if not icon:
            return Response(status_code=404)
        content, media_type = icon
        return Response(content, media_type=media_type, headers={"Cache-Control": "private, max-age=86400"})

    @router.get("/folders", response_model=list[FolderView])
    def folders():
        return conversations().folders()

    @router.post("/folders", response_model=FolderView, status_code=201)
    def create_folder(body: FolderCreate):
        return conversations().create_folder(body)

    @router.put("/folders/{folder_id}", response_model=FolderView)
    def rename_folder(folder_id: str, body: FolderCreate):
        return conversations().rename_folder(folder_id, body)

    @router.delete("/folders/{folder_id}")
    def delete_folder(folder_id: str):
        return conversations().delete_folder(folder_id)

    @router.get("/history", response_model=ChatHistory)
    def export_all_conversations():
        return export_history(runtime.repository)

    @router.get("/sessions/{session_id}/history", response_model=ChatHistory)
    def export_conversation(session_id: str):
        return export_history(runtime.repository, session_id)

    @router.get("/sessions/{session_id}/search", response_model=AgentHistorySearch)
    def search_conversation(session_id: str, q: str, limit: int = 100, offset: int = 0):
        return search_history(runtime.repository, session_id, q, limit=limit, offset=offset)

    @router.post(
        "/history", response_model=HistoryImportResult, status_code=201,
        openapi_extra={"requestBody": {"required": True, "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/ChatHistory"}},
        }}},
    )
    async def import_conversations(request: Request):
        from starlette.concurrency import run_in_threadpool

        repository = runtime.repository
        epoch = repository.ws.epoch
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_ARCHIVE_BYTES:
                raise UserError("历史归档超过 20 MB", "history_too_large", 413)
            data.extend(chunk)

        def restore():
            try:
                archive = ChatHistory.model_validate_json(data)
            except ValidationError as error:
                raise UserError("历史归档格式无效", "invalid_history", 422) from error
            with repository.ws.lock:
                if repository.ws.epoch != epoch or runtime.repository is not repository:
                    raise UserError("项目已切换，请重新导入", "workspace_changed", 409)
                return {"conversation_ids": import_history(repository, archive)}

        return await run_in_threadpool(restore)

    @router.patch("/sessions/{session_id}", response_model=AgentSessionView)
    def patch_session(session_id: str, body: SessionPatch):
        if body.model_selection is not None:
            view = runtime.config.view(body.model_selection)
            if not view.configured:
                raise UserError("所选模型暂不可用", view.reason or "model_selection_unavailable", 409)
        return conversations().update_session(session_id, body)

    @router.delete("/sessions/{session_id}")
    def delete_session(session_id: str):
        with runtime.ws.lock:
            return conversations().delete_session(session_id, runtime.repository.list_runs())

    @router.get("/sessions/{session_id}/code-draft", response_model=CodeDraft)
    async def get_code_draft(session_id: str, path: str):
        with runtime.ws.lock:
            conversations().get(session_id)
            return CodeDraftStore(runtime.ws, session_id).get(path)

    @router.put("/sessions/{session_id}/code-draft", response_model=CodeDraft)
    async def update_code_draft(session_id: str, body: CodeDraftUpdate):
        with runtime.ws.lock:
            conversations().get(session_id)
            return CodeDraftStore(runtime.ws, session_id).update(body)

    @router.post("/sessions/{session_id}/title:generate", response_model=AgentTitleResult, status_code=202)
    async def regenerate_title(session_id: str, wait: bool = False):
        with runtime.ws.lock:
            conversations().get(session_id)
            candidates = [run for run in runtime.repository.list_runs()
                          if run["conversation_id"] == session_id and not run.get("parent_run_id")]
            candidates = visible_runs(candidates)
            if not candidates:
                raise UserError("会话还没有任务", "conversation_empty", 409)
            first = candidates[0]
            excerpt = first.get("archived_answer")
            if first.get("imported"):
                config = runtime.config.view()
                if not config.configured:
                    raise UserError("尚未配置可用模型", "model_not_configured", 409)
                first = first | {"model_snapshot": config.config.model_dump(mode="json")}
            task = runtime.titles.schedule(first, excerpt, force=True)
        updated = await asyncio.shield(task) if wait and task else None
        return {"scheduled": task is not None, "session": updated}

    @router.get("/references", response_model=list[ReferenceView])
    def references(q: str = "", types: str = "", limit: int = 30):
        wanted = [item for item in types.split(",") if item] or None
        return search_references(runtime.ws, q, wanted, limit)

    @router.get("/attachments", response_model=list[AttachmentView])
    def attachments(conversation_id: str | None = None):
        return Attachments(runtime.ws).list(conversation_id)

    @router.post("/attachments", response_model=list[AttachmentView], status_code=201)
    def register_attachments(body: AttachmentRegister):
        return Attachments(runtime.ws, runtime.access).register_paths(body)

    @router.post("/attachments:upload", response_model=AttachmentView, status_code=201)
    def upload_attachment(body: AttachmentUpload):
        return Attachments(runtime.ws).upload(body)

    @router.get("/attachments/{attachment_id}", response_model=AttachmentView)
    def attachment(attachment_id: str):
        return Attachments(runtime.ws).get(attachment_id)

    @router.get("/attachments/{attachment_id}/preview.png")
    def attachment_preview(attachment_id: str, max_side: int = 512):
        return Response(Attachments(runtime.ws).thumbnail(attachment_id, max_side),
                        media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @router.get("/attachments/{attachment_id}/content")
    def attachment_content(attachment_id: str):
        store = Attachments(runtime.ws)
        view = store.get(attachment_id)
        path = store.path(view)
        if path.suffix.lower() == ".pptx":
            from .attachment_readers import read_powerpoint

            if not path.is_file():
                raise UserError("附件文件不存在", "attachment_missing", 404)
            slides = read_powerpoint(path, page_end=10, limit=4000)
            text = "\n\n".join(f"第 {slide['page']} 页\n{slide['text']}" for slide in slides["pages"])
            if slides["next_page"]:
                text += f"\n\n共 {slides['page_count']} 页，预览前 10 页。"
            return PlainTextResponse(text, headers={"Cache-Control": "no-store"})
        if path.suffix.lower() not in {
            ".pdf", ".docx", ".xlsx", ".xls", ".txt", ".md", ".csv", ".tsv", ".json",
            ".geojson", ".log", ".xml", ".yaml", ".yml", ".ini", ".toml",
            ".mp3", ".wav", ".m4a", ".ogg", ".webm", ".mp4", ".mov",
        }:
            raise UserError("暂不支持此格式预览", "preview_unavailable", 415)
        if not path.is_file():
            raise UserError("附件文件不存在", "attachment_missing", 404)
        if path.stat().st_size > 25 * 1024 * 1024:
            raise UserError("附件超过 25 MB，无法预览", "preview_too_large", 413)
        return FileResponse(path, media_type=view.media_type, filename=view.name,
                            headers={"Cache-Control": "no-store"})

    @router.get("/memory/settings", response_model=MemorySettings)
    def memory_settings():
        return MemorySettings.model_validate(runtime.settings.read().get("agent_memory") or {})

    @router.put("/memory/settings", response_model=MemorySettings)
    def update_memory_settings(body: MemorySettings):
        runtime.settings.write({"agent_memory": body.model_dump()})
        return body

    @router.get("/memories", response_model=list[MemoryView])
    def memories(q: str = "", scope: str = "all", status: str = "all", kind: str = "all",
                 limit: int = 100, offset: int = 0, all_workspaces: bool = False):
        return runtime.memory.search(
            q, workspace_id(), scope=scope, status=status, kind=kind,
            limit=limit, offset=offset, allow_all_workspaces=cross_project_memory(all_workspaces),
        )

    @router.post("/memories", response_model=MemoryView, status_code=201)
    def create_memory(body: MemoryCreate):
        if body.scope == "workspace" and not body.workspace_name:
            if name := workspace_name():
                body = body.model_copy(update={"workspace_name": name})
        return runtime.memory.create(body, workspace_id(), {"actor": "user"})

    @router.get("/memories/{memory_id}", response_model=MemoryView)
    def memory(memory_id: str, all_workspaces: bool = False):
        return runtime.memory.get(
            memory_id, workspace_id(), allow_all_workspaces=cross_project_memory(all_workspaces),
        )

    @router.patch("/memories/{memory_id}", response_model=MemoryView)
    def update_memory(memory_id: str, body: MemoryUpdate, all_workspaces: bool = False):
        return runtime.memory.update(
            memory_id, body, workspace_id(), reason="用户停用",
            allow_all_workspaces=cross_project_memory(all_workspaces),
        )

    @router.delete("/memories/{memory_id}")
    def delete_memory(memory_id: str, all_workspaces: bool = False):
        return runtime.memory.delete(
            memory_id, workspace_id(), allow_all_workspaces=cross_project_memory(all_workspaces),
        )

    @router.get("/runs/{run_id}/tasks", response_model=list[TaskView])
    def tasks(run_id: str):
        return run_tasks(runtime.repository, run_id)

    @router.post("/tasks/batch", response_model=TaskBatchResponse)
    def tasks_batch(body: TaskBatchRequest):
        return batch_tasks(runtime.repository, body)

    @router.get("/runs/{run_id}/display", response_model=AgentDisplaySnapshot)
    def run_display(run_id: str):
        return display_snapshot(runtime.repository, run_id)

    @router.get("/runs/{run_id}/executions/{execution_id}/logs/{stream}", response_model=LogPage)
    def execution_log(run_id: str, execution_id: str, stream: str, offset: int = 0,
                      limit: int = 65536):
        runtime.repository.get_run(run_id)
        return read_log(runtime.ws, run_id, execution_id, stream, offset, limit)

    @router.get("/runs/{run_id}/agui")
    def agui_stream(run_id: str, after: int = 0, last_event_id: str = Header(default="")):
        from .agui import sse

        runtime.repository.get_run(run_id)
        cursor = int(last_event_id) if last_event_id.isdigit() else max(after, 0)
        return StreamingResponse(sse(runtime.repository, run_id, cursor,
                                     live_events=runtime.live_model_frames.events, batch_bytes=65536),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @router.get("/runs/{run_id}/surfaces")
    def run_surfaces(run_id: str):
        return [item.model_dump(mode="json") for item in surfaces().load(run_id).values()]

    @router.post("/runs/{run_id}/openui/{surface_id}/actions", response_model=AgentRunView,
                 status_code=202)
    async def openui_action(run_id: str, surface_id: str, body: OpenUiAction):
        run = runtime.repository.get_run(run_id)
        surface = surfaces().record_action(run_id, surface_id, body)
        prompt = action_prompt(surface, body)
        if run["status"] in {"queued", "running", "waiting_job"}:
            return runtime.add_input(run_id, "openui-" + body.request_id, prompt)
        return runtime.create(AgentRunCreate(
            request_id="openui-" + body.request_id, prompt=prompt,
            conversation_id=run["conversation_id"], observation_id=run.get("observation_id"),
            experiment_id=run.get("experiment_id"), task_id=runtime.resolve_run_task(run),
            web_mode=run.get("web_mode", "off"), reasoning_effort=run.get("reasoning_effort"),
        ))

    @router.get("/library", response_model=LibraryView)
    def library_entries():
        return LibraryView(entries=library().entries(), workspace_id=runtime.ws.binding()["workspace_id"])

    @router.get("/library/entries/{entry_id}", response_model=LibraryEntry)
    def library_entry(entry_id: str):
        return library().get(entry_id)

    @router.post("/library/entries/{entry_id}/change", response_model=LibraryView)
    def library_change(entry_id: str, body: LibraryChange):
        library().change(entry_id, body)
        return library_entries()

    @router.post("/library/scripts", response_model=LibraryEntry)
    async def library_script(body: LibraryScriptSave):
        return await library().save_script(body)

    @router.post("/library/skills", response_model=LibraryEntry)
    def library_skill(body: LibrarySkillSave):
        return library().save_skill(body)

    @router.post("/library/mcp", response_model=LibraryEntry)
    def library_mcp(body: LibraryMCPSave):
        return library().save_mcp(body)

    @router.post("/library/entries/{entry_id}/inspect-mcp", response_model=list[dict])
    async def library_mcp_tools(entry_id: str):
        return await library().inspect_mcp(entry_id)

    @router.get("/plot-context/{observation_id}", response_model=PlotContext)
    def plot_context(observation_id: str):
        return proposals().context(observation_id)

    @router.post("/proposals", response_model=ProposalView)
    def create_proposal(body: ProposalCreate):
        return proposals().create(body)

    @router.get("/proposals/{proposal_id}", response_model=ProposalView)
    def get_proposal(proposal_id: str):
        return proposals().get(proposal_id)

    @router.post("/proposals/{proposal_id}:apply", response_model=ProposalView)
    def apply_proposal(proposal_id: str, body: ProposalAction):
        return proposals().apply(proposal_id, body.expected_version, actor="human")

    @router.post("/proposals/{proposal_id}:reject", response_model=ProposalView)
    def reject_proposal(proposal_id: str, body: ProposalAction):
        return proposals().reject(proposal_id, body.expected_version)

    @router.post("/proposals/{proposal_id}:rebase", response_model=ProposalView)
    def rebase_proposal(proposal_id: str, body: ProposalAction):
        return proposals().rebase(proposal_id, body)

    @router.post("/runs/{run_id}/handoff", response_model=HandoffView)
    async def handoff(run_id: str, body: HandoffRequest):
        result = proposals().handoff(run_id, body)
        run = runtime.repository.get_run(run_id)
        if body.action == "takeover" and run["status"] in {"queued", "running", "waiting_job"}:
            runtime.control(run_id, "handoff-pause-" + body.request_id, "pause")
        return result

    @router.get("/config", response_model=AgentConfigView)
    def config():
        return runtime.config.view()

    @router.get("/profiles", response_model=AgentProfilesView)
    def profiles():
        return runtime.config.profiles_view()

    @router.put("/profiles", response_model=AgentProfilesView)
    def update_profiles(body: AgentProfilesWrite):
        return runtime.config.save_profiles(body)

    @router.get("/profiles/{profile_id}/models", response_model=list[str])
    async def profile_models(profile_id: str, check_only: bool = False):
        return await runtime.config.discover_models(profile_id, check_only=check_only)

    @router.get("/snapshot", response_model=AgentSnapshot)
    def snapshot():
        return runtime.snapshot()

    @router.get("/sessions", response_model=list[AgentSessionView])
    def sessions():
        return runtime.repository.list_sessions()

    @router.put("/sessions/{session_id}", response_model=AgentSessionView)
    def rename_session(session_id: str, body: AgentSessionUpdate):
        return conversations().update_session(session_id, SessionPatch(title=body.title))

    @router.get("/mcp-connections", response_model=list[MCPConnection])
    def mcp_connections():
        return runtime.settings.read().get("agent_mcp_connections", [])

    @router.put("/mcp-connections", response_model=list[MCPConnection])
    def update_mcp_connections(body: list[MCPConnection]):
        from ..core import UserError
        runtime.require_idle()
        if len({item.id for item in body}) != len(body):
            raise UserError("MCP 连接名称重复", "mcp_duplicate_connection", 409)
        values = [item.model_dump(mode="json") for item in body]
        runtime.settings.write({"agent_mcp_connections": values})
        return values

    @router.get("/artifacts/{artifact_id}", response_model=ArtifactView)
    def artifact(artifact_id: str):
        return artifact_view(runtime.ws, artifact_id)

    def _resolve_bot_fallback(artifact_id: str):
        bot_svc = getattr(runtime, "bot_service", None)
        if bot_svc is None:
            return None
        path = bot_svc.resolve_sendable_file(artifact_id)
        import mimetypes

        media_type, _ = mimetypes.guess_type(path.name)
        return path, media_type or "application/octet-stream"

    @router.get("/artifacts/{artifact_id}/local-file", response_model=ArtifactLocalFile)
    def artifact_local_file(artifact_id: str):
        from ..core import UserError

        try:
            path, _ = public_artifact_path(runtime.ws, artifact_id)
        except UserError:
            fb = _resolve_bot_fallback(artifact_id)
            if fb is None:
                raise
            path, _ = fb
        return ArtifactLocalFile(path=str(path), name=path.name)

    @router.get("/artifacts/{artifact_id}/preview.png")
    def artifact_png_preview(artifact_id: str, max_side: int = 1280):
        from ..core import UserError

        try:
            png = artifact_image_preview(runtime.ws, artifact_id, max_side)
        except UserError:
            fb = _resolve_bot_fallback(artifact_id)
            if fb is None:
                raise
            from .attachments import render_preview

            path, _ = fb
            pkind = "raster" if path.suffix.lower() in {".tif", ".tiff", ".img"} else "image"
            png = render_preview(path, pkind, max(128, min(max_side, 2560)))
        return Response(
            png,
            media_type="image/png",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @router.get("/artifacts/{artifact_id}/content")
    def artifact_content(artifact_id: str):
        from ..core import UserError

        try:
            path, media_type = public_artifact_path(runtime.ws, artifact_id)
        except UserError:
            fb = _resolve_bot_fallback(artifact_id)
            if fb is None:
                raise
            path, media_type = fb
        if path.stat().st_size > 25 * 1024 * 1024:
            raise UserError("产物超过 25 MB，无法直接内嵌预览", "preview_too_large", 413)
        return FileResponse(path, media_type=media_type, filename=path.name,
                            headers={"Cache-Control": "no-store"})

    @router.get("/artifacts/{artifact_id}/preview", response_model=ArtifactPreview)
    def preview(artifact_id: str, offset: int = 0, limit: int = 16384):
        return artifact_preview(runtime.ws, artifact_id, offset, limit)

    @router.post("/runs", response_model=AgentRunView, status_code=202)
    async def create_run(body: AgentRunCreate):
        return runtime.create(body)

    @router.get("/runs", response_model=list[AgentRunView])
    def runs():
        return runtime.repository.list_runs()

    @router.get("/runs/{run_id}", response_model=AgentRunView)
    def run(run_id: str):
        return runtime.repository.get_run(run_id)

    @router.get("/runs/{run_id}/events", response_model=list[AgentEventView])
    def events(run_id: str, after: int = 0):
        return runtime.repository.list_events(run_id, after=max(after, 0))

    @router.get("/runs/{run_id}/stream")
    def stream(run_id: str, last_event_id: str = Header(default="")):
        # UIMessage reconstruction replays this run's complete saved chunks; business event
        # cursors belong to /events and are never confused with UI protocol offsets.
        runtime.repository.get_run(run_id)
        return StreamingResponse(
            runtime.stream(run_id), media_type="text/event-stream",
            headers={"x-vercel-ai-ui-message-stream": "v1", "Cache-Control": "no-cache"},
        )

    @router.post("/runs/{run_id}:cancel", response_model=AgentControlView)
    async def cancel(run_id: str, body: AgentControl):
        return runtime.control(run_id, body.request_id, "cancel")

    @router.post("/runs/{run_id}:pause", response_model=AgentControlView)
    async def pause(run_id: str, body: AgentControl):
        return runtime.control(run_id, body.request_id, "pause")

    @router.post("/runs/{run_id}:continue", response_model=AgentRunView, status_code=202)
    async def continue_run(run_id: str, body: AgentContinue):
        return runtime.continue_run(run_id, body.request_id, answer=body.answer)

    @router.post("/runs/{run_id}:approve", response_model=AgentRunView, status_code=202)
    async def approve(run_id: str, body: AgentApproval):
        return runtime.resolve_approvals(
            run_id, body.request_id, {item.tool_call_id: item.approved for item in body.decisions},
        )

    @router.post("/runs/{run_id}/inputs", response_model=AgentRunView, status_code=202)
    async def add_input(run_id: str, body: AgentInput):
        return runtime.add_input(run_id, body.request_id, body.prompt, body.new_intent)

    return router
