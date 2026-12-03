"""Personal Bot upper-layer coordinator: Soul, Cross-Project Memory, Delegation, Proactive Engine & Channels.

Upgrades the global `home` runtime into a persistent Personal Assistant (`bot-main` main conversation
stream) sitting above Project Agents and the CV Model Ops Agent.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger
from pydantic import BaseModel, Field
from pydantic_ai.toolsets import FunctionToolset

from ..core import Access, Settings, UserError, inside, sqlite_readonly_uri, uid
from ..db import Workspace
from ..jobs import Events, Jobs
from .artifacts import PUBLIC_DELIVERABLE_TYPES, public_artifact_path
from .attachments import Attachments, AttachmentUpload
from .bot_projects import (
    BotDelegationManager,
    BotDelegationView,
    _extract_assistant_answer,
    bot_project_tools,
    known_project_paths,
)
from .bot_scheduler import (
    BotHeartbeatState,
    BotNotificationKind,
    BotNotificationView,
    BotScheduler,
    BotStateDB,
    bot_schedule_tools,
    is_heartbeat_ok,
)
from .bot_soul import BotConfig, BotSoulStore, bot_soul_tools
from .channels.base import (
    ChannelGateway,
    ChannelHealthView,
    InboundChannelBatch,
    bot_channel_tools,
)
from .channels.wechat_ilink import WeChatILinkChannel, media_kind_for_path
from .models import AgentRunCreate
from .openui import SurfaceStore
from .openui_image import render_surface_to_png
from .private_paths import is_private_agent_path
from .public_identifiers import hide_internal_identifiers

if TYPE_CHECKING:
    from .runtime import AgentRuntimeService

BOT_MAIN_CONVERSATION_ID = "bot-main"
BOT_HEARTBEAT_CONVERSATION_ID = "bot-heartbeat-internal"
BOT_DEFAULT_TITLE = "个人助理"


class BotOverview(BaseModel):
    conversation_id: str = BOT_MAIN_CONVERSATION_ID
    config: BotConfig
    heartbeat: BotHeartbeatState
    unread_count: int = 0
    active_delegations: int = 0
    enabled_schedules: int = 0
    channels: list[ChannelHealthView] = Field(default_factory=list)


BOT_INSTRUCTIONS = """You are the upper-layer Personal Bot (个人助理) of the breeding phenotype platform.
You maintain a single continuous relationship with the user across Desktop and external messaging
channels (such as WeChat), with global memory shared across all projects and experiments.

Operational rules:
1. Project Inspection, Instant Previews & Delegation:
   - Use `list_known_projects` and `inspect_project_overview` to inspect projects, experiments,
     observations (including each observation's `datasets`), Jobs, outcomes, and conversations.
   - When the user asks to view or receive an observation/dataset RGB orthomosaic, DSM, or raster
     preview image (`.jpg` / `.png`), call `export_project_raster_preview` DIRECTLY — do NOT
     delegate a script task or wrap the image inside a DOCX! On Desktop turns, embed
     `Image("artifact:<artifact_id>", "<说明>")` inside `render_ui`; on `[微信消息]` turns, any
     image artifact exported or bound via `publish_project_deliverable` in this turn is
     AUTOMATICALLY sent directly as a WeChat photo (`image_item`)!
   - Use `read_task_conversation` when you need the detailed Q&A or artifacts of a specific Project
     Agent or CV Model Ops conversation.
   - For multi-step domain work inside a breeding project (data import, preprocessing, plot editing,
     phenotyping calculations, statistical screening, or domain report generation), call
     `delegate_project_task` (or `delegate_cv_task` for CV Model Ops). Both tools automatically
     publish a live clickable sub-agent status card in the conversation and wake you upon completion.
   - You can create DOCX/XLSX/PDF summaries directly via `office_documents`, and open/create projects
     via `open_project` / `create_project` when the user asks on Desktop.
   - For ordinary non-geospatial plant image collections or sequences, delegate to CV Model Ops with the exact
     user-supplied source/model/reference directories and experimental-unit metadata. Do not create
     geographic projects, observations, CRS or plots for these images. The CV Agent owns image-series
     extraction, repeated-measures analysis, plots and saved pipeline reproduction. Independent leaf
     photographs and manual-measurement correlations use leaf-area-correlation and agent-authored
     research scripts. Do not create artificial times or reuse unrelated prior study results.
     Loading its Skill does not add CV execution tools to the Bot. Review the latest few visible
     child turns with read_task_conversation; delegate a precise follow-up if source-level inspection
     is needed. Prefer the newest corrected result over older prose in the conversation.
   - `code_*` file tools operate only on the isolated code draft directory, not user data. Do not
     probe external data with code_list_directory or copy data into a code draft to escape that scope.
     Use domain source-inspection/reference tools through the appropriate delegated Agent.
2. Global Memory & Soul:
   - `search_memory(scope='all')` searches across personal preferences AND all projects/experiments.
   - Save durable cross-project lessons, breeding material notes, and user habits with `save_memory`.
   - When the user asks to adjust your persona, name, tone, or periodic patrol rules, use
     `read_bot_soul` / `update_bot_soul`.
3. Proactive Scheduling & Channels:
   - Use `create_bot_schedule`, `list_bot_schedules`, `update_bot_schedule`, `delete_bot_schedule`
     whenever the user asks for a timed reminder, delayed follow-up, or recurring routine.
   - `push_channel_message` supports sending images (`.jpg`, `.png`, `.webp`) AND documents
     (`.pdf`, `.docx`, `.xlsx`, `.csv`) by artifact ID or project deliverable path — never wrap an
     image inside a `.docx` just to push it.
   - If the current prompt starts with `[微信消息]`:
     * Any image/document artifacts created in this turn (such as `export_project_raster_preview` or
       `office_documents`) AND any structured `render_ui` / `show_result_table` / `show_result_sections`
       surfaces are AUTOMATICALLY delivered to the user's WeChat! Do NOT call `push_channel_message`
       to duplicate files or text already produced in this turn (only use `push_channel_message` when
       forwarding an existing artifact/file from an earlier or delegated run).
     * Omit interactive `@ToAssistant` follow-up `Button`s inside `render_ui` on `[微信消息]` turns,
       and NEVER call desktop-only `show_classic_page`, `show_classic_pages`, or `show_classic_results`.
"""


class BotService:
    """Coordinates the Personal Bot runtime, background delegations, proactive scheduler, and channels."""

    def __init__(
        self,
        settings: Settings,
        bot_runtime: AgentRuntimeService,
        bot_events: Events,
        project_runtime: AgentRuntimeService,
        modelops_runtime: AgentRuntimeService,
        root_jobs: Jobs,
        access: Access,
    ):
        self.settings = settings
        self.bot_runtime = bot_runtime
        self.bot_events = bot_events
        self.project_runtime = project_runtime
        self.modelops_runtime = modelops_runtime

        self.soul = BotSoulStore(settings.directory)
        self.state_db = BotStateDB(settings.directory)
        self.scheduler = BotScheduler(self.state_db, self.soul)
        self.delegations = BotDelegationManager(
            settings, self.state_db, project_runtime, modelops_runtime, root_jobs, access,
        )
        self.gateway = ChannelGateway()
        self.wechat = WeChatILinkChannel(
            settings.directory,
            on_alert=self._on_channel_alert,
            on_state_change=self._emit_bot_updated,
        )
        self.gateway.register(self.wechat)

        self.scheduler.on_schedule_due = self._on_schedule_due
        self.scheduler.on_heartbeat_due = self._on_heartbeat_due
        self.scheduler.on_change = self._emit_bot_updated
        self.delegations.on_delegation_settled = self._on_delegation_settled
        self.delegations.on_change = self._emit_bot_updated

        # Wire settlement hooks on Project and ModelOps runtimes.
        self.project_runtime.on_run_settled = self._on_child_runtime_settled
        self.modelops_runtime.on_run_settled = self._on_child_runtime_settled

        self._loop: asyncio.AbstractEventLoop | None = None
        self._turn_lock = asyncio.Lock()
        self._active_wechat_run_id: str | None = None
        self._latest_wechat_ctx: dict[str, str] = {}
        self._bg_tasks: set[asyncio.Task] = set()

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.gateway.set_inbound_handler(self.handle_inbound_channel_batch)
        self.scheduler.start()
        self.gateway.start_all()

    async def shutdown(self) -> None:
        await self.scheduler.shutdown()
        await self.gateway.shutdown_all()
        if self._bg_tasks:
            for task in list(self._bg_tasks):
                task.cancel()
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
            self._bg_tasks.clear()
        await self.delegations.shutdown()
        self._loop = None

    def _spawn_bg(self, coro) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        task = self._loop.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def _ensure_main_session(self) -> None:
        from ..db import Entity

        stamp_title = self.soul.read_config().bot_name or BOT_DEFAULT_TITLE
        with self.bot_runtime.ws.session() as session:
            row = session.get(Entity, BOT_MAIN_CONVERSATION_ID)
            if row is None:
                from ..core import now

                ts = now()
                session.add(
                    Entity(
                        id=BOT_MAIN_CONVERSATION_ID,
                        kind="agent_session",
                        name=BOT_DEFAULT_TITLE,
                        data={
                            "id": BOT_MAIN_CONVERSATION_ID,
                            "title": BOT_DEFAULT_TITLE,
                            "current_run_id": None,
                            "title_source": "manual",
                            "folder_id": None,
                            "pinned": True,
                            "bot_main": True,
                            "bot_name": stamp_title,
                            "created_at": ts,
                            "updated_at": ts,
                        },
                        created_at=ts,
                        updated_at=ts,
                    )
                )
            elif row.deleted_at is not None:
                row.deleted_at = None

    def overview(self) -> BotOverview:
        active_dels = sum(
            1 for item in self.delegations.list_delegations(limit=50)
            if item.status in {"queued", "running", "waiting_job", "waiting_approval", "waiting_input"}
        )
        enabled_scheds = len(self.scheduler.list_schedules(include_disabled=False))
        return BotOverview(
            conversation_id=BOT_MAIN_CONVERSATION_ID,
            config=self.soul.read_config(),
            heartbeat=self.scheduler.heartbeat_state(),
            unread_count=self.state_db.unread_count(),
            active_delegations=active_dels,
            enabled_schedules=enabled_scheds,
            channels=self.gateway.list_health(offline=True),
        )

    def _emit_bot_updated(self) -> None:
        try:
            self.bot_events.publish("bot.updated", {"unread_count": self.state_db.unread_count()})
        except Exception:
            pass

    def _record_notification(
        self,
        *,
        kind: BotNotificationKind,
        title: str,
        preview: str,
        run_id: str | None = None,
    ) -> BotNotificationView:
        note = self.state_db.add_notification(kind=kind, title=title, preview=preview, run_id=run_id)
        try:
            self.bot_events.publish("bot.notification", note.model_dump(mode="json"))
        except Exception:
            pass
        return note

    def _on_channel_alert(self, title: str, detail: str) -> None:
        self._record_notification(kind="alert", title=title, preview=detail)

    def toolsets(self, *, read_only: bool = False, vision: bool = False) -> list[FunctionToolset]:
        return [
            bot_soul_tools(self.soul, read_only=read_only),
            bot_project_tools(
                self.delegations,
                bot_runtime=self.bot_runtime,
                resolve_sendable_file=self.resolve_sendable_file,
                read_only=read_only,
                vision=vision,
            ),
            bot_schedule_tools(self.scheduler, read_only=read_only),
            bot_channel_tools(self.gateway, self.resolve_sendable_file, read_only=read_only),
        ]

    def soul_instructions(self) -> str:
        """The Bot's changeable context: name, desktop project and SOUL.md.

        `BOT_INSTRUCTIONS` is constant and belongs in the agent's literal instructions, ahead of this
        block, so every Bot conversation shares that cached prefix.
        """
        view = self.soul.view()
        open_note = (
            f"Desktop currently has project open at: {self.project_runtime.ws.path}"
            if self.project_runtime.ws.path is not None
            else "No project is open on the desktop right now (you can still inspect or delegate to any known project in the background)."
        )
        return (
            f"Your configured assistant name is 「{view.config.bot_name}」.\n"
            f"{open_note}\n\n"
            f"<bot_soul>\n{view.soul.strip()}\n</bot_soul>"
        )

    def _candidate_workspaces(self) -> list[Workspace]:
        workspaces: list[Workspace] = [self.bot_runtime.ws]
        if self.project_runtime.ws.path is not None:
            workspaces.append(self.project_runtime.ws)
        workspaces.extend(m.workspace for m in self.delegations.mounted.values() if m.workspace.path)
        return workspaces

    def _render_wechat_surfaces(self, run_id: str) -> list[Path]:
        """Render OpenUI surfaces of `run_id` into PNG images exclusively for WeChat delivery."""
        try:
            surfaces = SurfaceStore(self.bot_runtime.repository).load(run_id)
        except Exception as error:
            logger.warning("Failed to load OpenUI surfaces for WeChat render ({})", type(error).__name__)
            return []
        if not surfaces:
            return []
        out_dir = self.wechat.root / "rendered_ui"
        workspaces = self._candidate_workspaces()
        rendered: list[Path] = []
        for surface in surfaces.values():
            if surface.deleted:
                continue
            try:
                png = render_surface_to_png(
                    surface,
                    out_dir=out_dir,
                    workspaces=workspaces,
                    fallback_resolver=self.resolve_sendable_file,
                )
                if png is not None and png.is_file():
                    rendered.append(png)
            except Exception as error:
                logger.warning(
                    "OpenUI surface {} image render failed ({}): {}",
                    surface.surface_id,
                    type(error).__name__,
                    error,
                )
        return rendered

    def resolve_sendable_file(self, reference: str) -> Path:
        """Safely resolve an artifact ID or deliverable file path across Bot and known project workspaces."""
        ref = reference.strip().removeprefix("artifact:").strip()
        if not ref:
            raise UserError("文件引用不能为空", "empty_file_reference", 422)

        allowed_dirs = {"results", "reports", "outputs", "exports", "figures", "thumbnails", "artifacts"}
        workspaces = self._candidate_workspaces()
        if self.modelops_runtime.ws.path is not None:
            workspaces.append(self.modelops_runtime.ws)

        def _valid_deliverable(candidate: Path) -> bool:
            if not candidate.is_file() or is_private_agent_path(candidate):
                return False
            if candidate.suffix.lower() not in PUBLIC_DELIVERABLE_TYPES:
                return False
            if candidate.stat().st_size > 25 * 1024 * 1024:
                raise UserError("待发送文件超过 25 MB 上限", "sendable_file_too_large", 413)
            return True

        # 1. Check artifact ID in live workspaces (Bot, open project, mounted projects, modelops).
        for ws in workspaces:
            if ws.path is None:
                continue
            try:
                path, _ = public_artifact_path(ws, ref)
                if _valid_deliverable(path):
                    return path
            except UserError as err:
                if err.code == "sendable_file_too_large":
                    raise
            try:
                art = ws.get("artifact", ref).get("data") or {}
                if rel := art.get("path_rel"):
                    candidate = inside(ws.require(), rel)
                    if _valid_deliverable(candidate):
                        return candidate
            except UserError as err:
                if err.code == "sendable_file_too_large":
                    raise

        # 2. Check artifact ID across all known closed project SQLite databases.
        known_roots = known_project_paths(self.settings, self.project_runtime.ws, self.delegations.access)
        for root in known_roots:
            db_file = root / "yzpt.db"
            if not db_file.is_file():
                continue
            try:
                with sqlite3.connect(sqlite_readonly_uri(db_file), uri=True) as conn:
                    row = conn.execute(
                        "SELECT data FROM entity WHERE id = ? AND kind = 'artifact' AND deleted_at IS NULL",
                        (ref,),
                    ).fetchone()
                if row:
                    adata = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
                    if rel := adata.get("path_rel"):
                        candidate = inside(root, rel)
                        if _valid_deliverable(candidate):
                            return candidate
            except sqlite3.DatabaseError:
                continue

        # 3. Check relative or absolute file path inside live workspaces and known project roots.
        candidate_roots = [
            *(ws.require().resolve() for ws in workspaces if ws.path is not None),
            *(r.resolve() for r in known_roots),
        ]
        seen_roots: list[Path] = []
        for root in candidate_roots:
            if root not in seen_roots:
                seen_roots.append(root)
        for root in seen_roots:
            try:
                candidate = inside(root, ref)
                rel_parts = candidate.relative_to(root).parts
                if rel_parts and rel_parts[0] in allowed_dirs and _valid_deliverable(candidate):
                    return candidate
            except UserError as err:
                if err.code == "sendable_file_too_large":
                    raise
                continue
        raise UserError(
            "未找到可发送的成果文件（支持已登记的图像/文档产物 ID，或项目 results/outputs/reports/thumbnails 下的图像与文档）",
            "sendable_file_not_found",
            404,
        )

    # --- Wait & Extract Helpers -----------------------------------------------

    async def _wait_for_idle_main(self) -> None:
        while True:
            busy = [
                active.task for run_id, active in list(self.bot_runtime.active.items())
                if self.bot_runtime.repository.get_run(run_id).get("conversation_id") == BOT_MAIN_CONVERSATION_ID
            ]
            if not busy:
                return
            await asyncio.gather(*busy, return_exceptions=True)

    async def _execute_and_collect(
        self,
        *,
        request_id: str,
        prompt: str,
        conversation_id: str = BOT_MAIN_CONVERSATION_ID,
        attachment_ids: list[str] | None = None,
    ) -> tuple[dict, str, list[Path]]:
        self.bot_runtime.ws.ensure()
        if conversation_id == BOT_MAIN_CONVERSATION_ID:
            self._ensure_main_session()
            await self._wait_for_idle_main()
        run = self.bot_runtime.create(
            AgentRunCreate(
                request_id=request_id,
                prompt=prompt,
                conversation_id=conversation_id,
                attachment_ids=attachment_ids or [],
            )
        )
        active = self.bot_runtime.active.get(run["id"])
        if active is not None:
            await asyncio.gather(active.task, return_exceptions=True)

        # Follow automatic job_watches continuations on the Bot workspace if any.
        latest = self.bot_runtime.repository.get_run(run["id"])
        while latest.get("status") == "waiting_job" or latest.get("continuation_run_id"):
            if cont_id := latest.get("continuation_run_id"):
                cont_active = self.bot_runtime.active.get(cont_id)
                if cont_active is not None:
                    await asyncio.gather(cont_active.task, return_exceptions=True)
                latest = self.bot_runtime.repository.get_run(cont_id)
                continue
            await asyncio.sleep(0.3)
            latest = self.bot_runtime.repository.get_run(latest["id"])
            if latest.get("status") not in {"waiting_job", "queued", "running"}:
                break

        messages = self.bot_runtime.repository.load_messages(latest["id"])
        answer = _extract_assistant_answer(messages, latest.get("message"))
        if answer:
            answer = hide_internal_identifiers(answer)
        files: list[Path] = []
        for art in self.bot_runtime.ws.list("artifact"):
            adata = art.get("data") or {}
            if adata.get("run_id") == latest["id"] and adata.get("path_rel"):
                try:
                    candidate = inside(self.bot_runtime.ws.require(), adata["path_rel"])
                    if candidate.is_file() and not is_private_agent_path(candidate):
                        files.append(candidate)
                except UserError:
                    pass
        return latest, answer, files

    # --- Inbound WeChat Batch Handling ----------------------------------------

    def _register_inbound_attachments(self, batch: InboundChannelBatch) -> list[str]:
        self.bot_runtime.ws.ensure()
        store = Attachments(self.bot_runtime.ws)
        attachment_ids: list[str] = []
        for item in batch.items:
            if not item.media_path or item.kind == "voice":
                continue
            path = Path(item.media_path)
            if not path.is_file() or path.stat().st_size > 40 * 1024 * 1024:
                continue
            import base64 as b64

            mime, _ = mimetypes.guess_type(item.file_name or path.name)
            try:
                uploaded = store.upload(
                    AttachmentUpload(
                        name=item.file_name or path.name,
                        media_type=mime or "application/octet-stream",
                        data_base64=b64.b64encode(path.read_bytes()).decode("ascii"),
                        conversation_id=BOT_MAIN_CONVERSATION_ID,
                    )
                )
                attachment_ids.append(str(uploaded["id"]))
            except Exception as error:
                logger.warning("Failed to attach inbound WeChat file ({})", type(error).__name__)
        return attachment_ids

    @staticmethod
    def _format_inbound_prompt(batch: InboundChannelBatch) -> str:
        segments: list[str] = []
        for item in batch.items:
            prefix = ""
            if item.quoted_text:
                prefix = f"> 引用前文：{item.quoted_text[:300]}\n"
            body = item.text.strip()
            if not body:
                if item.file_name:
                    body = f"[发送了文件：{item.file_name}]"
                elif item.kind == "image":
                    body = "[发送了一张图片，请结合附件查看]"
                elif item.kind == "voice":
                    body = "[发送了一条未能转写文字的语音]"
                else:
                    body = f"[{item.kind}]"
            if item.media_error:
                body += f"（媒体接收异常：{item.media_error}）"
            segments.append(prefix + body)
        joined = "\n".join(segments).strip()
        return f"[微信消息]\n{joined}"

    async def handle_inbound_channel_batch(self, batch: InboundChannelBatch) -> None:
        if batch.context_token:
            self._latest_wechat_ctx[batch.sender_id] = batch.context_token

        prompt = self._format_inbound_prompt(batch)
        # If a WeChat run is ALREADY mid-flight, inject this follow-up burst directly into the active run!
        if self._active_wechat_run_id and self._active_wechat_run_id in self.bot_runtime.active:
            try:
                self.bot_runtime.add_input(
                    self._active_wechat_run_id,
                    f"wx-in-{batch.first_message_id}-{uid()[:6]}",
                    prompt,
                )
                return
            except Exception:
                pass

        if not self.bot_runtime.config.view().configured:
            await self.wechat.send_reply_text(
                batch.sender_id,
                batch.context_token,
                "尚未在桌面端「设置 → 模型」中配置可用的大模型，请先在电脑端完成配置后再试。",
                idempotency_key=f"wx-nomodel:{batch.first_message_id}",
            )
            await self.wechat.set_typing(batch.sender_id, active=False)
            return

        attachment_ids = await asyncio.to_thread(self._register_inbound_attachments, batch)

        async def keep_typing(stop_evt: asyncio.Event) -> None:
            while not stop_evt.is_set():
                try:
                    await asyncio.wait_for(stop_evt.wait(), timeout=22.0)
                except TimeoutError:
                    await self.wechat.set_typing(batch.sender_id, active=True)

        stop_typing = asyncio.Event()
        typing_task = asyncio.create_task(keep_typing(stop_typing))
        try:
            async with self._turn_lock:
                self.bot_runtime.ws.ensure()
                self._ensure_main_session()
                await self._wait_for_idle_main()
                req_id = f"wx-{batch.first_message_id}-{uid()[:6]}"
                created = self.bot_runtime.create(
                    AgentRunCreate(
                        request_id=req_id,
                        prompt=prompt,
                        conversation_id=BOT_MAIN_CONVERSATION_ID,
                        attachment_ids=attachment_ids,
                    )
                )
                self._active_wechat_run_id = created["id"]
                try:
                    active = self.bot_runtime.active.get(created["id"])
                    if active is not None:
                        await asyncio.gather(active.task, return_exceptions=True)
                finally:
                    self._active_wechat_run_id = None

                final_run = self.bot_runtime.repository.get_run(created["id"])
                msgs = self.bot_runtime.repository.load_messages(final_run["id"])
                answer = _extract_assistant_answer(msgs, final_run.get("message"))
                if answer:
                    answer = hide_internal_identifiers(answer)
                surface_images = await asyncio.to_thread(self._render_wechat_surfaces, final_run["id"])
                if not answer and not surface_images:
                    answer = (
                        f"处理消息时遇到异常：{final_run.get('message') or '请稍后重试'}"
                        if final_run.get("status") == "failed"
                        else "已收到并处理。"
                    )
                files: list[Path] = []
                for art in self.bot_runtime.ws.list("artifact"):
                    adata = art.get("data") or {}
                    if adata.get("run_id") == final_run["id"] and adata.get("path_rel"):
                        try:
                            candidate = inside(self.bot_runtime.ws.require(), adata["path_rel"])
                            if candidate.is_file() and not is_private_agent_path(candidate):
                                files.append(candidate)
                        except UserError:
                            pass

                # Pre-send context_token refresh: use the freshest token received from this sender.
                reply_ctx = (
                    self._latest_wechat_ctx.get(batch.sender_id)
                    or self.wechat.latest_context_token(batch.sender_id)
                    or batch.context_token
                )
                seen_paths: set[Path] = set()
                dedup_ui: list[Path] = []
                for p in surface_images:
                    rp = p.resolve()
                    if rp not in seen_paths:
                        seen_paths.add(rp)
                        dedup_ui.append(p)
                image_files: list[Path] = []
                doc_files: list[Path] = []
                for p in files:
                    rp = p.resolve()
                    if rp in seen_paths:
                        continue
                    seen_paths.add(rp)
                    if media_kind_for_path(p) == 2:
                        image_files.append(p)
                    else:
                        doc_files.append(p)

                failed_pre_media: list[str] = []
                # Send rendered OpenUI surfaces and image previews FIRST so "详见上方图/表" matches WeChat order!
                for idx, img_path in enumerate(dedup_ui[:5]):
                    try:
                        await self.wechat.send_file(
                            img_path,
                            to_user_id=batch.sender_id,
                            context_token=reply_ctx,
                            proactive=not bool(reply_ctx),
                            idempotency_key=f"wx-reply-ui:{batch.first_message_id}:{idx}",
                        )
                    except Exception as error:
                        logger.warning("WeChat UI image send failed ({}): {}", type(error).__name__, error)
                for idx, img_path in enumerate(image_files[:5]):
                    try:
                        sent_ok = await self.wechat.send_file(
                            img_path,
                            to_user_id=batch.sender_id,
                            context_token=reply_ctx,
                            proactive=not bool(reply_ctx),
                            idempotency_key=f"wx-reply-img:{batch.first_message_id}:{idx}",
                        )
                        if not sent_ok:
                            failed_pre_media.append(img_path.name)
                    except Exception as error:
                        logger.warning("WeChat preview image send failed ({}): {}", type(error).__name__, error)
                        failed_pre_media.append(img_path.name)

                if failed_pre_media:
                    names = "、".join(failed_pre_media[:3])
                    note = f"（注：图片「{names}」上传微信通道失败，桌面端已保存预览，可稍后重试发送。）"
                    answer = f"{answer}\n\n{note}".strip() if answer else note

                if answer:
                    await self.wechat.send_reply_text(
                        batch.sender_id,
                        reply_ctx,
                        answer,
                        idempotency_key=f"wx-reply:{batch.first_message_id}",
                    )

                failed_docs: list[str] = []
                for idx, file_path in enumerate(doc_files[:5]):
                    try:
                        sent_ok = await self.wechat.send_file(
                            file_path,
                            to_user_id=batch.sender_id,
                            context_token=reply_ctx,
                            proactive=not bool(reply_ctx),
                            idempotency_key=f"wx-reply-file:{batch.first_message_id}:{idx}",
                        )
                        if not sent_ok:
                            failed_docs.append(file_path.name)
                    except Exception as error:
                        logger.warning("WeChat attachment send failed ({}): {}", type(error).__name__, error)
                        failed_docs.append(file_path.name)
                if failed_docs:
                    names = "、".join(failed_docs[:3])
                    await self.wechat.send_reply_text(
                        batch.sender_id,
                        reply_ctx,
                        f"附件「{names}」上传微信通道失败，请在桌面端查看或稍后重试。",
                        idempotency_key=f"wx-reply-file-err:{batch.first_message_id}",
                    )
        finally:
            stop_typing.set()
            typing_task.cancel()
            await asyncio.gather(typing_task, return_exceptions=True)
            await self.wechat.set_typing(batch.sender_id, active=False)

    # --- Proactive Schedule, Heartbeat & Delegation Callbacks -----------------

    async def _on_schedule_due(self, schedule) -> tuple[str | None, bool, str | None]:
        if not self.bot_runtime.config.view().configured:
            return None, False, "尚未配置可用模型"
        prompt = (
            f"[定时任务触发：{schedule.title}]\n"
            f"{schedule.prompt}\n\n"
            "请直接执行上述计划任务，并面向用户给出清晰、精炼的汇报或提醒。"
        )
        async with self._turn_lock:
            latest, answer, files = await self._execute_and_collect(
                request_id=f"sched-{schedule.id}-{uid()[:8]}",
                prompt=prompt,
                conversation_id=BOT_MAIN_CONVERSATION_ID,
            )
        if latest.get("status") == "failed":
            return latest["id"], False, latest.get("message") or "运行失败"
        if answer:
            self._record_notification(
                kind="schedule", title=schedule.title, preview=answer, run_id=latest["id"],
            )
            cfg = self.soul.read_config()
            if schedule.push_wechat and cfg.wechat_push_enabled:
                ui_images = await asyncio.to_thread(self._render_wechat_surfaces, latest["id"])
                img_files = [f for f in files if media_kind_for_path(f) == 2]
                doc_files = [f for f in files if media_kind_for_path(f) != 2]
                await self.gateway.broadcast_proactive(
                    answer,
                    pre_files=[*ui_images, *img_files],
                    files=doc_files,
                    idempotency_key=f"sched:{latest['id']}",
                )
        return latest["id"], not bool(answer), None

    async def _on_heartbeat_due(self) -> tuple[str | None, bool, str | None]:
        if not self.bot_runtime.config.view().configured:
            return None, True, None
        hb_md = self.soul.read_heartbeat_text().strip()
        prompt = (
            "[后台心跳巡检]\n"
            "请按以下 HEARTBEAT.md 清单核查当前跨项目委派、待办与记忆状态：\n\n"
            f"{hb_md}\n\n"
            "重要规则：如果没有任何值得打扰用户的新进展、风险或到期提醒，只回复 `HEARTBEAT_OK`；"
            "如果确实发现了需要告知用户的事项，请直接写出给用户的简短汇报正文（不要包含 HEARTBEAT_OK）。"
        )
        # Run heartbeat check on internal session first so silent ticks never pollute `bot-main`!
        latest, answer, files = await self._execute_and_collect(
            request_id=f"hb-{uid()[:10]}",
            prompt=prompt,
            conversation_id=BOT_HEARTBEAT_CONVERSATION_ID,
        )
        if latest.get("status") == "failed":
            return latest["id"], False, latest.get("message") or "巡检执行失败"
        if is_heartbeat_ok(answer):
            return latest["id"], True, None

        # Actionable finding! Deliver into main stream + notifications + WeChat.
        async with self._turn_lock:
            outreach_run, outreach_answer, outreach_files = await self._execute_and_collect(
                request_id=f"hb-outreach-{uid()[:8]}",
                prompt=(
                    "[主动巡检提醒]\n"
                    f"你在后台巡检中发现了以下需要向用户汇报的事项，请直接以自然精炼的语气告知用户：\n\n{answer}"
                ),
                conversation_id=BOT_MAIN_CONVERSATION_ID,
            )
        final_text = outreach_answer or answer
        all_files = [*files, *outreach_files]
        self._record_notification(
            kind="heartbeat", title="个人助理主动提醒", preview=final_text, run_id=outreach_run["id"],
        )
        if self.soul.read_config().wechat_push_enabled:
            ui_images = await asyncio.to_thread(self._render_wechat_surfaces, outreach_run["id"])
            img_files = [f for f in all_files if media_kind_for_path(f) == 2]
            doc_files = [f for f in all_files if media_kind_for_path(f) != 2]
            await self.gateway.broadcast_proactive(
                final_text,
                pre_files=[*ui_images, *img_files],
                files=doc_files,
                idempotency_key=f"hb:{outreach_run['id']}",
            )
        return outreach_run["id"], False, None

    def _on_child_runtime_settled(
        self, runtime: AgentRuntimeService, run: dict, answer: str | None,
    ) -> None:
        # 1. Check if this belongs to a Bot-initiated delegation.
        delegation = self.delegations.find_by_conversation(run["conversation_id"])
        if delegation is not None:
            self.delegations.handle_runtime_settled(runtime, run, answer)
            return

        # 2. Ordinary desktop-initiated task: honor A4 (`exceptions_only` vs `all`).
        if run.get("parent_run_id"):
            return
        status = run.get("status", "")
        if status in {"queued", "running", "waiting_job", "cancelled", "interrupted"}:
            return
        cfg = self.soul.read_config()
        if not cfg.proactive_enabled:
            return
        should_notify = status in {"failed", "waiting_approval", "waiting_input"} or (
            cfg.notify_desktop_tasks == "all" and status == "completed"
        )
        if not should_notify:
            return
        proj_list = runtime.ws.list("project") if runtime.ws.path else []
        proj_name = proj_list[0]["name"] if proj_list else "工作区"
        label_map = {
            "failed": "执行失败",
            "waiting_approval": "等待人工确认",
            "waiting_input": "等待补充输入",
            "completed": "已完成",
        }
        state_label = label_map.get(status, status)
        detail = (answer or run.get("message") or run.get("prompt", ""))[:260]
        alert_text = f"**[{proj_name}] 任务{state_label}**\n目标：{run.get('prompt', '')[:120]}\n说明：{detail}"
        self._record_notification(kind="alert", title=f"{proj_name} · 任务{state_label}", preview=detail)
        if cfg.wechat_push_enabled and self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(
                lambda: self._spawn_bg(
                    self.gateway.broadcast_proactive(
                        alert_text,
                        idempotency_key=f"desk-task:{run['id']}:{status}",
                    )
                )
            )

    def _on_delegation_settled(
        self, delegation: BotDelegationView, run: dict, answer: str | None,
    ) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        self._loop.call_soon_threadsafe(
            lambda: self._spawn_bg(self._deliver_delegation_outcome(delegation, run, answer))
        )

    def _collect_child_run_evidence(self, delegation: BotDelegationView, run: dict) -> str:
        sections: list[str] = []
        surfaces = [
            s for s in (run.get("ui_surfaces") or {}).values()
            if isinstance(s, dict) and not s.get("deleted") and s.get("program")
        ]
        if surfaces:
            ui_blocks = [
                f"  - [{s.get('title') or s.get('surface_id') or 'surface'}]\n```openui\n{str(s['program'])[:4000]}\n```"
                for s in surfaces[:4]
            ]
            sections.append("- 下层 Agent 渲染的 OpenUI 界面内容：\n" + "\n".join(ui_blocks))

        target_root = (
            self.modelops_runtime.ws.path
            if delegation.target_kind == "modelops"
            else (Path(delegation.project_path) if delegation.project_path else None)
        )
        db_file = target_root / "yzpt.db" if target_root else None
        if db_file and db_file.is_file() and run.get("id"):
            try:
                with sqlite3.connect(sqlite_readonly_uri(db_file), uri=True) as conn:
                    arows = conn.execute(
                        "SELECT id, name, data FROM entity WHERE kind = 'artifact' AND deleted_at IS NULL"
                        " AND json_extract(data, '$.run_id') = ?",
                        (run["id"],),
                    ).fetchall()
                if arows:
                    art_lines = []
                    for aid, aname, raw in arows[:20]:
                        adata = json.loads(raw) if isinstance(raw, str) else (raw or {})
                        rel = str(adata.get("path_rel") or "")
                        if not rel or target_root is None:
                            continue
                        try:
                            candidate = inside(target_root, rel)
                        except UserError:
                            continue
                        if (
                            not candidate.is_file()
                            or is_private_agent_path(candidate)
                            or candidate.suffix.lower() not in PUBLIC_DELIVERABLE_TYPES
                        ):
                            continue
                        art_lines.append(
                            f"  - artifact_id=`{aid}` | 名称={aname or adata.get('name') or candidate.name} | 路径={rel}"
                        )
                    if art_lines:
                        sections.append(
                            "- 下层 Agent 登记的公开成果（如需随本次回复一并展示并推送到微信，请调用 `publish_project_deliverable` 传入 `artifact_id`）：\n"
                            + "\n".join(art_lines[:8])
                        )
            except sqlite3.DatabaseError:
                pass
        return ("\n" + "\n".join(sections)) if sections else ""

    async def _deliver_delegation_outcome(
        self, delegation: BotDelegationView, run: dict, answer: str | None,
    ) -> None:
        status = run.get("status", delegation.status)
        excerpt = (answer or run.get("message") or "（无纯文本摘要，详见下方界面或产物）")[:2400]
        extra_evidence = self._collect_child_run_evidence(delegation, run)
        # The desktop renders this prompt as a result card; keep its markers in sync with
        # apps/desktop/src/agentic/delegationCallback.ts.
        callback_prompt = (
            f"[委派任务回调 · {delegation.project_name}]\n"
            f"- 委派目标：{delegation.goal[:400]}\n"
            f"- 当前状态：{status}\n"
            f"- 会话 ID：{delegation.conversation_id}\n"
            f"- 下层 Agent 返回摘要：\n{excerpt}{extra_evidence}\n\n"
            "请基于真实返回结果向用户作简明汇报（若状态为 waiting_approval 或 waiting_input，请提醒用户在桌面端对应项目或模型工坊确认；"
            "若包含结构化表格/指标，可用 render_ui 组织展示；若生成了用户索要的图片或文档成果，可调用 `publish_project_deliverable` 绑定对应 `artifact_id`）。"
            "汇总时保留下层结果的单位、样本范围、假设与限制；区分已验证事实和推测。"
            "某一输入或统计量复现一致，只能支持直接受检的环节，不能据此宣称未参与该计算的模型或整个流程已获验证。"
            "发生过失败、重复计算或监督纠偏时如实保留；纠正后的成功结果不能改写为全程零失败、零重复或无人干预。"
            + ("本次委派允许微信通知，系统按渠道配置投递；不要重复调用 push_channel_message。"
               if delegation.push_wechat else "本次委派仅在桌面汇报；禁止发送微信或其他外部渠道消息。")
        )
        if not self.bot_runtime.config.view().configured:
            return
        async with self._turn_lock:
            # A newer child answer can settle while this callback waits behind a long Bot turn.
            # Do not enqueue an obsolete failure or superseded scientific interpretation.
            if self.delegations.get_delegation(delegation.id).latest_run_id != run["id"]:
                return
            latest, bot_reply, bot_files = await self._execute_and_collect(
                request_id=f"del-cb-{delegation.id}-{run['id'][:10]}",
                prompt=callback_prompt,
                conversation_id=BOT_MAIN_CONVERSATION_ID,
            )
        if self.delegations.get_delegation(delegation.id).latest_run_id != run["id"]:
            return
        final_text = bot_reply or f"项目「{delegation.project_name}」委派任务状态更新（{status}）：\n{excerpt[:600]}"
        self._record_notification(
            kind="delegation",
            title=f"{delegation.project_name} · 委派结果",
            preview=final_text,
            run_id=latest["id"],
        )
        cfg = self.soul.read_config()
        if delegation.push_wechat and cfg.wechat_push_enabled:
            ui_images = await asyncio.to_thread(self._render_wechat_surfaces, latest["id"])
            img_files = [f for f in bot_files if media_kind_for_path(f) == 2]
            doc_files = [f for f in bot_files if media_kind_for_path(f) != 2]
            await self.gateway.broadcast_proactive(
                final_text,
                pre_files=[*ui_images, *img_files],
                files=doc_files,
                idempotency_key=f"del-push:{delegation.id}:{run['id']}",
            )
