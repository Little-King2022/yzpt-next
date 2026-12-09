from __future__ import annotations

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from loguru import logger
from rio_tiler.colormap import cmap
from rio_tiler.errors import TileOutsideBounds
from rio_tiler.io import Reader
from sqlalchemy.exc import IntegrityError

from . import model_library
from . import schemas as s
from .asr import AsrRequest, AsrResult, AsrStatus, SpeechRecognizer
from .core import Access, Settings, UserError, inside, merge_params
from .db import MODEL_FRAME_PENDING, Workspace
from .jobs import Events, Jobs
from .mcp_server_settings import MCPServerSettings, MCPServerStatus, MCPServerUpdate
from .parameters import layer_params
from .plots import Plots, template, valid_crs
from .preprocess.tools import Request as PreprocessRequest
from .runtime import gpu_info
from .services.entity_navigation import EntityTarget, EntityType, ProjectLocation, resolve_entity
from .services.ordering import (
    ExperimentArrange,
    LayerArrange,
    LayerEntry,
    ObservationArrange,
    arrange_experiments,
    arrange_layers,
    arrange_observations,
    layer_order,
    sort_experiments,
)
from .system_metrics import SystemTelemetrySampler
from .workflow_api import workflow_router

PREFIX = "/api/v1"


def create_app(
    token: str | None = None, desktop_key: str | None = None, settings: Settings | None = None
) -> FastAPI:
    token = token or os.environ.get("YZPT_TOKEN") or secrets.token_urlsafe(32)
    desktop_key = desktop_key or os.environ.get("YZPT_DESKTOP_KEY") or secrets.token_urlsafe(32)
    settings = settings or Settings()
    access = Access()
    ws = Workspace(settings)
    events = Events()
    jobs = Jobs(ws, events)
    plots = Plots(ws)
    telemetry_sampler = SystemTelemetrySampler()
    from .agent.backend_repair import RepairStatus, repair_enabled, repair_record, repair_status
    from .agent.mcp_transport import LazyMCPApp
    from .agent.runtime import AgentRuntimeService
    from .agent.ui import BearerProtectedApp, agent_router

    agent_runtime = AgentRuntimeService(ws, settings, jobs, access, plots)
    from .agent.home import ActiveRuntime, HomeWorkspace

    home_workspace = HomeWorkspace(settings)
    home_events = Events()
    home_jobs = Jobs(home_workspace, home_events, share=jobs)
    events.home = home_workspace
    home_runtime = AgentRuntimeService(
        home_workspace, settings, home_jobs, access, None, home=True, project_workspace=ws,
    )
    from .cv import registry as cv_registry
    from .cv.workspace import ModelOpsWorkspace

    modelops_workspace = ModelOpsWorkspace(settings)
    modelops_events = Events()
    modelops_jobs = Jobs(modelops_workspace, modelops_events, share=jobs)
    cv_registry.configure(modelops_workspace, modelops_jobs, settings)
    modelops_runtime = AgentRuntimeService(
        modelops_workspace, settings, modelops_jobs, access, None, profile="modelops",
    )
    from .agent.bot_service import BotService
    from .bot_api import bot_router

    bot_service = BotService(
        settings, home_runtime, home_events, agent_runtime, modelops_runtime, jobs, access,
    )
    home_runtime.bot_service = bot_service
    active_runtime = ActiveRuntime(agent_runtime, home_runtime, modelops_runtime, bot_service.delegations)
    maintenance_available = repair_enabled()
    repair_fence: str | None = os.environ.get("YZPT_REPAIR_VERIFY") if maintenance_available else None
    active_mutations = 0

    @contextmanager
    def fence_backend(method: str):
        nonlocal active_mutations
        if not maintenance_available or method in {"GET", "HEAD", "OPTIONS"}:
            yield None
            return
        if repair_fence:
            yield JSONResponse(
                {"title": "Harness 正在自进化，请稍后重试", "code": "repair_draining", "status": 409},
                status_code=409,
                media_type="application/problem+json",
            )
            return
        active_mutations += 1
        try:
            yield None
        finally:
            active_mutations -= 1

    def create_mcp_app(*, external: bool = False):
        from .agent.mcp import create_mcp_server

        return create_mcp_server(ws, jobs, access, plots, external=external).streamable_http_app(
            streamable_http_path="/", json_response=True, stateless_http=True,
        )

    mcp_app = LazyMCPApp(create_mcp_app)
    external_mcp_app = LazyMCPApp(lambda: create_mcp_app(external=True))
    mcp_server_settings = MCPServerSettings(settings, external_mcp_app, fence_backend)
    mcp_bridge_token = os.environ.get("YZPT_MCP_BRIDGE_TOKEN") or os.environ.get("YZPT_WORKBUDDY_TOKEN")

    def restore_project() -> None:
        last = settings.read().get("last_workspace")
        if last and Path(last, "yzpt.db").is_file():
            try:
                ws.open(Path(last))
            except Exception:
                logger.exception("Unable to restore the previous workspace")

    def restore_shared_workspace(runtime: AgentRuntimeService, path: Path) -> None:
        if (path / "yzpt.db").is_file():
            try:
                runtime.ws.ensure()
            except Exception:
                logger.exception("Unable to restore {} Agent workspace", runtime.profile)

    @asynccontextmanager
    async def lifespan(_app):
        await asyncio.gather(
            asyncio.to_thread(restore_project),
            asyncio.to_thread(restore_shared_workspace, home_runtime, home_workspace.home_path),
            asyncio.to_thread(restore_shared_workspace, modelops_runtime, modelops_workspace.workshop_path),
        )
        for runtime in (home_runtime, modelops_runtime, agent_runtime):
            runtime.job_watches.start()
        bot_service.start()
        async with mcp_app.lifespan(), external_mcp_app.lifespan():
            try:
                await mcp_server_settings.start()
                yield
            finally:
                await mcp_server_settings.stop()
                await bot_service.shutdown()
                await agent_runtime.shutdown()
                await home_runtime.shutdown()
                await modelops_runtime.shutdown()
                await asyncio.to_thread(jobs.shutdown)
                await asyncio.to_thread(home_jobs.shutdown)
                await asyncio.to_thread(modelops_jobs.shutdown)
                ws.close()
                home_workspace.close()
                modelops_workspace.close()
                telemetry_sampler.close()

    def authorize(authorization: str = Header(default="")) -> None:
        if not secrets.compare_digest(authorization, "Bearer " + token):
            raise UserError("访问凭据无效", "unauthorized", 401)

    api = FastAPI(
        title="YZPT Desktop API",
        version="0.3.0",
        lifespan=lifespan,
        dependencies=[Depends(authorize)],
        responses={status: {"model": s.Problem} for status in [400, 401, 403, 404, 409, 422, 500]},
    )
    api.state.workspace, api.state.access, api.state.jobs, api.state.events = (
        ws,
        access,
        jobs,
        events,
    )
    api.state.agent_runtime = agent_runtime
    api.state.home_runtime = home_runtime
    api.state.bot_service = bot_service
    api.state.modelops_runtime = modelops_runtime
    api.state.modelops_workspace, api.state.modelops_jobs = modelops_workspace, modelops_jobs
    api.state.telemetry = telemetry_sampler
    from .demo import demo_router
    from .science_api import science_router

    api.include_router(science_router(ws, jobs, plots, access))
    api.include_router(demo_router(ws, settings, jobs, agent_runtime, home_runtime))
    api.include_router(agent_router(active_runtime))
    api.include_router(bot_router(bot_service))
    from .cv_api import cv_router

    api.include_router(cv_router(modelops_workspace, modelops_jobs, modelops_events, access, settings))
    if mcp_bridge_token and not secrets.compare_digest(mcp_bridge_token, token):
        bridge = BearerProtectedApp(mcp_server_settings.bridge, mcp_bridge_token)
        api.mount(PREFIX + "/mcp/local", bridge)
        api.mount(PREFIX + "/mcp/workbuddy", bridge)
    api.mount(PREFIX + "/mcp", BearerProtectedApp(mcp_app, token))

    @api.get(PREFIX + "/mcp-server", response_model=MCPServerStatus)
    async def get_mcp_server_settings(response: Response) -> MCPServerStatus:
        response.headers["Cache-Control"] = "no-store"
        return await mcp_server_settings.snapshot()

    @api.put(PREFIX + "/mcp-server", response_model=MCPServerStatus)
    async def put_mcp_server_settings(body: MCPServerUpdate, response: Response) -> MCPServerStatus:
        response.headers["Cache-Control"] = "no-store"
        return await mcp_server_settings.update(body)

    async def maintenance_fence(request: Request, call_next):
        path = request.url.path
        if path == "/shutdown" or path.startswith("/internal/backend-maintenance/"):
            return await call_next(request)
        with fence_backend(request.method) as blocked:
            return blocked if blocked is not None else await call_next(request)

    if maintenance_available:
        api.middleware("http")(maintenance_fence)

    def require_supervisor(key: str) -> None:
        if not maintenance_available or not secrets.compare_digest(key, desktop_key):
            raise UserError("自进化监督器不可用", "repair_unavailable", 403)

    def repair_runtime(record: dict):
        """The runtime whose repository holds the run that staged this repair."""
        if modelops_workspace.path and record["workspace_path"] == str(modelops_workspace.path):
            return modelops_runtime
        return agent_runtime

    @api.post("/internal/backend-maintenance/{identifier}/prepare", include_in_schema=False)
    async def prepare_repair(identifier: str, x_desktop_key: str = Header(default="")):
        nonlocal repair_fence
        require_supervisor(x_desktop_key)
        with ws.lock:
            record = repair_record(settings, ws, identifier, modelops_workspace)
            if record["state"] != "queued":
                raise UserError("自进化不再等待执行", "repair_not_queued", 422)
            try:
                origin = repair_runtime(record).repository.get_run(record["run_id"])
            except UserError as error:
                raise UserError("找不到发起自进化的任务", "repair_origin_missing", 422) from error
            if origin["status"] in {"queued", "running", "waiting_job"}:
                # The staging turn is still finishing; the supervisor keeps waiting for it.
                raise UserError("发起自进化的回合尚未结束", "repair_origin_running", 409)
            if origin["status"] != "completed":
                raise UserError("发起自进化的任务没有成功完成", "repair_origin_incomplete", 422)
            if repair_fence not in {None, identifier} or active_mutations:
                raise UserError("仍有项目操作正在执行", "repair_busy", 409)
            agent_runtime.require_idle()
            home_runtime.require_idle()
            modelops_runtime.require_idle()
            bot_service.delegations.require_all_idle()
            jobs.require_idle()
            home_jobs.require_idle()
            modelops_jobs.require_idle()
            repair_fence = identifier
            # The candidate must reopen the project that is open now (reported by /health). The
            # record's workspace may be the model workshop, which is not a project and always reopens.
            return {"workspace_path": str(ws.path) if ws.path else None}

    @api.post("/internal/backend-maintenance/{identifier}/release", include_in_schema=False)
    async def release_repair(identifier: str, x_desktop_key: str = Header(default="")):
        nonlocal repair_fence
        require_supervisor(x_desktop_key)
        if repair_fence == identifier:
            repair_fence = None
        return {"released": True}

    @api.post("/internal/backend-maintenance/{identifier}/resume", include_in_schema=False)
    async def resume_repaired_task(identifier: str, x_desktop_key: str = Header(default="")):
        """Continue the originating Agent run after an independently verified repair."""
        require_supervisor(x_desktop_key)
        record = repair_record(settings, ws, identifier, modelops_workspace)
        if record["state"] != "applied":
            raise UserError("自进化尚未验证生效", "repair_not_applied", 409)
        runtime = repair_runtime(record)
        scope = record.get("restart_scope", "backend")
        prompt = (
            f"独立监督器已验证并生效上一轮 Harness 自进化（repair_id={identifier}）。先用 read_backend_repair "
            "读取自进化状态，再重新检查原任务和输入数据；如果自进化已在当前运行环境生效，重试先前失败的领域操作"
            "并继续完成原任务。"
        )
        if scope == "application":
            prompt += "本次包含 Electron 主进程源码，需完整重启桌面应用后再验证依赖该代码的操作。"
        from .agent.models import AgentRunCreate

        origin = runtime.repository.get_run(record["run_id"])
        successor = runtime.create(AgentRunCreate(
            request_id=f"repair-resume-{identifier}", prompt=prompt,
            conversation_id=origin["conversation_id"], task_id=origin.get("task_id"),
            reasoning_effort=origin.get("reasoning_effort"), web_mode=origin.get("web_mode", "off"),
        ))
        return {"run_id": successor["id"], "restart_scope": scope}

    @api.get(PREFIX + "/agent/backend-repairs/{repair_id}", response_model=RepairStatus)
    def get_backend_repair(repair_id: str, path: str | None = None):
        if not maintenance_available:
            raise UserError("自进化监督器不可用", "repair_unavailable", 403)
        try:
            return repair_status(settings, ws, repair_id, path)
        except UserError as error:
            if error.code != "repair_wrong_project":
                raise
            return repair_status(settings, modelops_workspace, repair_id, path)

    origins = os.environ.get(
        "YZPT_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173,null"
    ).split(",")
    api.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Last-Event-ID", "Idempotency-Key", "X-Agent-Scope"],
    )

    @api.exception_handler(UserError)
    async def user_error(_request, error: UserError):
        return JSONResponse(
            {"title": error.title, "code": error.code, "status": error.status},
            status_code=error.status,
            media_type="application/problem+json",
        )

    @api.exception_handler(RequestValidationError)
    async def validation_error(_request, error):
        logger.warning("Validation failure at {}", [item["loc"] for item in error.errors()])
        return JSONResponse(
            {
                "title": "字段格式无效，请检查必填项与数值范围",
                "code": "validation_error",
                "status": 422,
            },
            status_code=422,
            media_type="application/problem+json",
        )

    @api.exception_handler(Exception)
    async def unexpected_error(_request, error):
        logger.opt(exception=error).error("API failure")
        return JSONResponse(
            {"title": "操作失败，请查看日志", "code": "internal_error", "status": 500},
            status_code=500,
            media_type="application/problem+json",
        )

    @api.exception_handler(IntegrityError)
    async def conflict_error(_request, error):
        logger.warning("Constraint failure: {}", error)
        return JSONResponse(
            {"title": "编码重复或关联数据无效", "code": "constraint_conflict", "status": 409},
            status_code=409,
            media_type="application/problem+json",
        )

    @api.post(PREFIX + "/grants", include_in_schema=False)
    def grant(body: s.PathRequest, x_desktop_key: str = Header(default="")) -> dict:
        if not secrets.compare_digest(x_desktop_key, desktop_key):
            raise UserError("系统路径授权无效", "forbidden", 403)
        if body.mode == "source":
            access.grant_source(body.path)
        else:
            access.grant(body.path)
        return {"granted": True, "mode": body.mode}

    @api.get("/health", response_model=s.Health)
    def health(probe_gpu: bool = True) -> dict:
        return {
            "version": "0.3.0",
            "status": "ready",
            "workspace": str(ws.path) if ws.path else None,
            "repair_id": os.environ.get("YZPT_REPAIR_VERIFY") if maintenance_available else None,
            "gpu": gpu_info() if probe_gpu else {},
        }

    @api.post("/shutdown")
    async def shutdown() -> dict:
        await bot_service.shutdown()
        await agent_runtime.shutdown()
        await home_runtime.shutdown()
        await modelops_runtime.shutdown()
        await asyncio.to_thread(jobs.shutdown)
        await asyncio.to_thread(home_jobs.shutdown)
        await asyncio.to_thread(modelops_jobs.shutdown)
        if hasattr(api.state, "server"):
            api.state.server.should_exit = True
        return {"stopping": True}

    @api.get(PREFIX + "/workspace", response_model=s.WorkspaceView)
    def workspace() -> dict:
        return ws.view()

    @api.get(PREFIX + "/workspace/result-file", include_in_schema=False)
    def result_file(path: str, workspace_path: str) -> dict[str, str]:
        from sqlalchemy import select

        from .agent.private_paths import is_private_agent_path
        from .db import Entity

        with ws.session() as session:
            root = ws.require()
            if workspace_path != str(root):
                raise UserError("项目已切换", "workspace_changed", 409)
            target = inside(root, path)
            if is_private_agent_path(target) or not target.is_file():
                raise UserError("成果文件不存在或不可访问", "artifact_missing", 404)
            reference = target.relative_to(root.resolve()).as_posix()
            artifact_id = session.scalar(select(Entity.id).where(
                Entity.kind == "artifact",
                Entity.deleted_at.is_(None),
                Entity.data["path_rel"].as_string() == reference,
            ).limit(1))
            if artifact_id is None:
                raise UserError("成果文件不存在或不可访问", "artifact_missing", 404)
            return {"path": str(target)}

    @api.post(PREFIX + "/workspace/create", response_model=s.WorkspaceView)
    def create_workspace(body: s.WorkspaceCreate) -> dict:
        with ws.lock:
            agent_runtime.require_idle()
            jobs.require_idle()
            return ws.create(access.selected(body.path), body.model_dump(exclude={"path"}))

    @api.post(PREFIX + "/workspace/open", response_model=s.WorkspaceView)
    async def open_workspace(body: s.PathRequest) -> dict:
        def open_selected() -> dict:
            with ws.lock:
                agent_runtime.require_idle()
                jobs.require_idle()
                target = access.selected(body.path)
                bot_service.delegations.release_background_project(target)
                return ws.open(target)

        result = await asyncio.to_thread(open_selected)
        agent_runtime.job_watches.reconcile()
        return result

    @api.post(PREFIX + "/workspace/close")
    def close_workspace() -> dict:
        with ws.lock:
            agent_runtime.require_idle()
            jobs.require_idle()
            ws.close()
            settings.write({"last_workspace": None})
        return {"closed": True}

    @api.put(PREFIX + "/project", response_model=s.Record)
    def update_project(body: s.ProjectUpdate) -> dict:
        return ws.update("project", ws.list("project")[0]["id"], body.model_dump())

    @api.get(PREFIX + "/experiments", response_model=list[s.Record])
    def experiments() -> list:
        return sort_experiments(ws.list("experiment"))

    @api.post(PREFIX + "/experiments:arrange", response_model=list[s.Record])
    def arrange_experiment_order(body: ExperimentArrange) -> list:
        return arrange_experiments(ws, body.experiment_ids)

    @api.get(PREFIX + "/navigation/{kind}/{identifier}", response_model=EntityTarget)
    def navigation(kind: EntityType, identifier: str, workspace_id: str | None = None,
                   experiment_id: str | None = None):
        return resolve_entity(ws, kind, identifier, workspace_id, experiment_id)

    @api.get(PREFIX + "/navigation/project", response_model=ProjectLocation)
    def project_location(identifier: str):
        from .agent.home import recent_projects

        for item in recent_projects(settings):
            if item["available"] and identifier in (item.get("id"), item["path"]):
                return ProjectLocation(path=item["path"])
        raise UserError("最近项目中没有可用的目标", "reference_not_found", 404)

    @api.post(PREFIX + "/experiments", response_model=s.Record)
    def add_experiment(body: s.ExperimentInput) -> dict:
        return ws.add(
            "experiment", body.model_dump(exclude_unset=True), ws.list("project")[0]["id"]
        )

    @api.put(PREFIX + "/experiments/{identifier}", response_model=s.Record)
    def update_experiment(identifier: str, body: s.ExperimentInput,
                          if_match: str | None = Header(default=None)) -> dict:
        return ws.update("experiment", identifier, body.model_dump(), revision=if_match)

    @api.delete(PREFIX + "/experiments/{identifier}", response_model=s.DeleteSummary)
    def delete_experiment(identifier: str, cascade: bool = False) -> dict:
        jobs.require_idle()
        return ws.delete("experiment", identifier, cascade)

    @api.get(PREFIX + "/experiments/{identifier}/delete-preview", response_model=s.DeleteSummary)
    def preview_experiment_delete(identifier: str) -> dict:
        return ws.preview_delete("experiment", identifier)

    @api.get(PREFIX + "/observations", response_model=list[s.Record])
    def observations(experiment_id: str | None = None) -> list:
        from .services.observations import list_observations

        return list_observations(ws, experiment_id)

    @api.post(PREFIX + "/observations:arrange", response_model=list[s.Record])
    def arrange_observation_order(body: ObservationArrange) -> list:
        return arrange_observations(ws, body.experiment_id, body.observation_ids)

    @api.get(PREFIX + "/observations/{identifier}/layers", response_model=list[LayerEntry])
    def observation_layers(identifier: str) -> list:
        return layer_order(ws, identifier)

    @api.post(PREFIX + "/observations/{identifier}/layers:arrange", response_model=list[LayerEntry])
    def arrange_observation_layers(identifier: str, body: LayerArrange) -> list:
        return arrange_layers(ws, identifier, body.layer_ids)

    @api.post(PREFIX + "/observations", response_model=s.Record)
    def add_observation(body: s.ObservationInput) -> dict:
        ws.get("experiment", body.experiment_id)
        ws.get("sensor", body.sensor_profile_id)
        return ws.add("observation", body.model_dump(), body.experiment_id)

    @api.put(PREFIX + "/observations/{identifier}", response_model=s.Record)
    def update_observation(identifier: str, body: s.ObservationInput,
                           if_match: str | None = Header(default=None)) -> dict:
        current = ws.get("observation", identifier)
        if current["parent_id"] != body.experiment_id:
            raise UserError("观测不能移动到其他实验", "parent_immutable")
        ws.get("sensor", body.sensor_profile_id)
        data = body.model_dump()
        if "growth_stage" not in body.model_fields_set:
            data.pop("growth_stage")
        return ws.update("observation", identifier, data, revision=if_match)

    @api.delete(PREFIX + "/observations/{identifier}", response_model=s.DeleteSummary)
    def delete_observation(identifier: str, cascade: bool = False) -> dict:
        jobs.require_idle()
        return ws.delete("observation", identifier, cascade)

    @api.get(PREFIX + "/observations/{identifier}/delete-preview", response_model=s.DeleteSummary)
    def preview_observation_delete(identifier: str) -> dict:
        return ws.preview_delete("observation", identifier)

    @api.get(PREFIX + "/observation-stats", response_model=list[s.ObservationStats])
    def observation_stats() -> list:
        return plots.stats()

    @api.get(PREFIX + "/effective-params/{kind}/{identifier}", response_model=s.EffectiveParams)
    def effective_params(kind: str, identifier: str) -> dict:
        if kind not in ("project", "experiment", "observation"):
            raise UserError("参数层级无效", "invalid_kind")
        project = ws.list("project")[0]
        layers = [("project", project["data"].get("default_params", {}))]
        record = ws.get(kind, identifier)
        if kind == "observation":
            experiment = ws.get("experiment", record["parent_id"])
            layers.append(("experiment", layer_params(experiment["data"], "experiment")))
        if kind != "project":
            layers.append((kind, layer_params(record["data"], kind)))
        return merge_params(*layers)

    @api.get(PREFIX + "/sensors", response_model=list[s.Record])
    def sensors() -> list:
        return ws.list("sensor")

    @api.post(PREFIX + "/sensors", response_model=s.Record)
    def add_sensor(body: s.SensorInput) -> dict:
        return ws.add("sensor", body.model_dump())

    @api.get(PREFIX + "/fields", response_model=list[s.Record])
    def fields(observation_id: str) -> list:
        ws.get("observation", observation_id)
        return ws.list("field", observation_id)

    @api.post(PREFIX + "/fields", response_model=s.Record)
    def add_field(body: s.FieldInput) -> dict:
        ws.get("observation", body.observation_id)
        valid_crs(body.crs)
        return ws.add("field", body.model_dump(), body.observation_id)

    @api.get(PREFIX + "/plots", response_model=s.PlotResult)
    def get_plots(observation_id: str) -> dict:
        return plots.collection(observation_id)

    @api.post(PREFIX + "/plots:batch", response_model=s.PlotResult)
    def save_plots(body: s.PlotSave) -> dict:
        return plots.save(body)

    @api.get(PREFIX + "/plot-templates", response_model=list[s.Record])
    def templates() -> list:
        return ws.list("plot_template")

    @api.post(PREFIX + "/plot-templates", response_model=s.PlotCollection)
    def add_template(body: s.TemplateInput) -> dict:
        collection = template(body)
        ws.add("plot_template", body.model_dump())
        return collection

    @api.post(PREFIX + "/plots:apply", response_model=s.PlotResult)
    def apply_plots(body: s.ApplyPlots) -> dict:
        return plots.apply(body.source_observation_id, body.target_observation_id)

    @api.get(PREFIX + "/drafts/{observation_id}", response_model=s.PlotCollection | None)
    def get_draft(observation_id: str):
        ws.get("observation", observation_id)
        records = [
            record for record in ws.list("draft", observation_id) if "collection" in record["data"]
        ]
        return records[0]["data"]["collection"] if records else None

    @api.put(PREFIX + "/drafts/{observation_id}")
    def put_draft(observation_id: str, body: s.DraftInput) -> dict:
        ws.get("observation", observation_id)
        records = [
            record for record in ws.list("draft", observation_id) if "collection" in record["data"]
        ]
        if records:
            ws.update("draft", records[0]["id"], body.model_dump())
        else:
            ws.add("draft", body.model_dump(), observation_id)
        return {"saved": True}

    @api.get(PREFIX + "/datasets", response_model=list[s.Record])
    def datasets(observation_id: str | None = None) -> list:
        from .preprocess.plot_crops import backfill_sizes

        return backfill_sizes(ws, ws.list("dataset", observation_id))

    @api.post(PREFIX + "/datasets:import", response_model=s.JobView)
    def import_dataset(body: s.ImportInput) -> dict:
        from .services.importing import submit_import

        access.selected(body.path)
        return submit_import(ws, jobs, body)

    @api.put(PREFIX + "/datasets/{identifier}", response_model=s.Record)
    def update_dataset(identifier: str, body: s.DatasetUpdate) -> dict:
        return ws.update("dataset", identifier, body.model_dump())

    @api.put(PREFIX + "/datasets/{identifier}/elevation", response_model=s.Record)
    def update_elevation(identifier: str, body: s.ElevationMetadata) -> dict:
        from .services.elevation import save_elevation

        return save_elevation(ws, identifier, body)

    @api.delete(PREFIX + "/datasets/{identifier}")
    def delete_dataset(identifier: str) -> dict:
        jobs.require_idle()
        ws.delete("dataset", identifier)
        return {"deleted": True}

    @api.post(PREFIX + "/datasets/{identifier}:reveal", status_code=204)
    def reveal_dataset(identifier: str) -> None:
        import subprocess

        path = inside(ws.require(), ws.get("dataset", identifier)["data"]["path_rel"])
        if not path.exists():
            raise UserError("数据文件已不存在", "not_found", 404)
        command = ["explorer", str(path)] if path.is_dir() else ["explorer", "/select,", str(path)]
        try:
            subprocess.Popen(command)
        except OSError as error:
            logger.exception("Unable to open Explorer")
            raise UserError("无法打开文件夹", "reveal_failed", 500) from error

    @api.get(PREFIX + "/datasets/{identifier}/thumbnail")
    def thumbnail(identifier: str):
        data = ws.get("dataset", identifier)["data"]
        if "thumbnail_rel" not in data:
            raise UserError("该数据没有缩略图", "not_found", 404)
        return FileResponse(inside(ws.require(), data["thumbnail_rel"]), media_type="image/png")

    @api.get(PREFIX + "/datasets/{identifier}/rows", response_model=s.TableRows)
    def table_rows(identifier: str, offset: int = 0, limit: int = 500) -> dict:
        import csv
        import itertools

        data = ws.get("dataset", identifier)["data"]
        if data["kind"] != "table" or offset < 0 or not 1 <= limit <= 5000:
            raise UserError("表格查询参数无效", "invalid_table_query")
        with inside(ws.require(), data["meta"].get("preview_rel", data["path_rel"])).open(
            encoding=data["meta"].get("encoding", "utf-8-sig"), newline=""
        ) as stream:
            reader = csv.DictReader(stream, delimiter="\t" if data["format"] == "tsv" else ",")
            return {
                "rows": list(itertools.islice(reader, offset, offset + limit)),
                "total": data["meta"]["row_count"],
            }

    @api.get(PREFIX + "/tiles/{identifier}/{z}/{x}/{y}.png")
    def tile(
        identifier: str,
        z: int,
        x: int,
        y: int,
        bands: str = "1,2,3",
        stretch: str = "percentile",
        colormap: str | None = None,
        semantic_background_visible: bool | None = None,
    ):
        data = ws.get("dataset", identifier)["data"]
        if data["kind"] != "raster":
            raise UserError("该数据不是栅格影像", "not_raster")
        try:
            indexes = tuple(int(index) for index in bands.split(","))
        except ValueError as error:
            raise UserError("波段组合无效", "invalid_bands") from error
        if (
            len(indexes) not in (1, 3)
            or any(i < 1 or i > data["meta"]["count"] for i in indexes)
            or not 0 <= z <= 30
        ):
            raise UserError("波段或瓦片参数无效", "invalid_bands")
        try:
            with Reader(str(inside(ws.require(), data["path_rel"]))) as reader:
                image = reader.tile(x, y, z, indexes=indexes, tilesize=256)
                if data["meta"].get("data_role") == "semantic_class_mask":
                    visible = semantic_background_visible
                    if visible is None:
                        visible = data.get("style", {}).get("semantic_background_visible") is True
                    color = dict(reader.colormap)
                    color[0] = (*color[0][:3], 255 if visible else 0)
                    color[255] = (0, 0, 0, 0)
                else:
                    ranges = []
                    for index in indexes:
                        stat = data["meta"]["statistics"][index - 1]
                        if stretch == "percentile":
                            low, high = stat["p2"], stat["p98"]
                        elif stretch == "std":
                            low, high = stat["mean"] - 2 * stat["std"], stat["mean"] + 2 * stat["std"]
                        else:
                            low, high = stat["min"], stat["max"]
                        ranges.append((low, max(high, low + 1e-9)))
                    image.rescale(in_range=ranges)
                    color = cmap.get(colormap) if colormap else None
                return Response(
                    image.render(img_format="PNG", colormap=color),
                    media_type="image/png",
                    headers={"Cache-Control": "private, max-age=3600"},
                )
        except TileOutsideBounds:
            return Response(status_code=204)
        except KeyError as error:
            raise UserError("色带无效", "invalid_colormap") from error

    @api.get(PREFIX + "/datasets/{identifier}/identify", response_model=s.IdentifyResult)
    def identify(identifier: str, lon: float, lat: float) -> dict:
        data = ws.get("dataset", identifier)["data"]
        if data["kind"] != "raster":
            raise UserError("该数据不是栅格影像", "not_raster")
        with Reader(str(inside(ws.require(), data["path_rel"]))) as reader:
            point = reader.point(lon, lat)
            return {"values": point.data.tolist(), "coordinates": [lon, lat]}

    @api.get(PREFIX + "/crs/resolution", response_model=s.CrsResolution)
    def crs_resolution(dataset_id: str, crs: str) -> dict:
        import rasterio

        from .preprocess.kernel import native_grid

        target = valid_crs(crs)
        dataset = ws.get("dataset", dataset_id)["data"]
        if dataset.get("kind") != "raster":
            raise UserError("须选择栅格数据集", "invalid_input")
        with rasterio.open(inside(ws.require(), dataset["path_rel"])) as source:
            transform, _, _ = native_grid(source, target)
        return {
            "resolution": abs(transform.a),
            "unit": target.axis_info[0].unit_name,
            "geographic": target.is_geographic,
        }

    @api.get(PREFIX + "/crs/{code}", response_model=s.CrsView)
    def crs_definition(code: str) -> dict:
        crs = valid_crs(code)
        return {"code": crs.to_string(), "definition": crs.to_proj4(), "name": crs.name}

    @api.post(PREFIX + "/crs:resolve", response_model=s.CrsView)
    def resolve_crs(body: s.CrsDefinitionInput) -> dict:
        crs = valid_crs(body.crs)
        horizontal = next((part for part in crs.sub_crs_list if part.is_projected or part.is_geographic), crs)
        horizontal = horizontal.to_2d()
        return {"code": body.crs, "definition": horizontal.to_proj4(), "name": horizontal.name}

    @api.post(PREFIX + "/plots:import", response_model=s.JobView)
    def import_plots(body: s.VectorImport) -> dict:
        access.selected(body.path)
        ws.get("observation", body.observation_id)
        return jobs.submit("vector_import", "导入小区", body.model_dump())

    @api.post(PREFIX + "/plots:export", response_model=s.JobView)
    def export_plots(body: s.VectorExport) -> dict:
        output = access.selected(body.path)
        expected = {"GeoJSON": ".geojson", "GPKG": ".gpkg", "ESRI Shapefile": ".shp"}[body.format]
        if output.suffix.lower() != expected:
            raise UserError("文件扩展名与导出格式不一致", "format_mismatch")
        return jobs.submit(
            "vector_export",
            "导出小区",
            body.model_dump() | {"collection": plots.collection(body.observation_id)},
        )

    @api.post(PREFIX + "/plots:auto-label", response_model=s.JobView)
    def auto_label(body: s.AutoLabelInput) -> dict:
        if body.model_id:
            addin = model_library.resolve(body.model_id)
            if not model_library.task_compatible(addin.task, "plot_segmentation"):
                raise UserError("该模型不用于数字小区分割", "model_task_mismatch")
            body = body.model_copy(
                update={
                    "model_path": addin.path,
                    "model_sha256": addin.sha256,
                    "model_source": addin.source,
                }
            )
        else:
            access.selected(body.model_path or "")
        dataset = ws.get("dataset", body.dataset_id)
        if dataset["data"]["kind"] != "raster":
            raise UserError("自动标注需要栅格影像", "not_raster")
        return jobs.submit(
            "auto_label",
            "自动标注",
            body.model_dump()
            | {"path_rel": dataset["data"]["path_rel"], "observation_id": dataset["parent_id"]},
        )

    @api.get(PREFIX + "/models", response_model=list[model_library.ModelAddin])
    def list_models() -> list[model_library.ModelAddin]:
        return model_library.scan()

    @api.post(PREFIX + "/models:install", response_model=model_library.ModelAddin)
    def install_model(body: s.PathRequest) -> model_library.ModelAddin:
        from .cv import service as cv_service

        return cv_service.install_model(modelops_workspace, access.selected(body.path))

    @api.delete(PREFIX + "/models/{identifier}", status_code=204)
    def delete_model(identifier: str) -> None:
        # Same semantics as the workshop and the CV Agent: detach the candidate, record the release.
        from .cv import service as cv_service

        cv_service.delete_model(modelops_workspace, identifier)

    @api.get(PREFIX + "/datasets/{identifier}/calibration-header", response_model=s.CalibrationHeader)
    def get_calibration_header(identifier: str):
        from .services.preprocessing import calibration_header

        return calibration_header(ws, identifier)

    @api.get(PREFIX + "/crs", response_model=list[s.CrsOption])
    def search_crs(q: str = "", near: str | None = None):
        from .preprocess.crs import search

        return search(q, near)

    @api.get(PREFIX + "/plot-crops", response_model=list[s.RecordData])
    def get_plot_crops(observation_id: str, source_dataset_id: str | None = None):
        from .preprocess.plot_crops import plot_crops

        return plot_crops(ws, observation_id, source_dataset_id)

    @api.get(PREFIX + "/tool-drafts/{observation_id}/{tool}", response_model=s.ToolDraft | None)
    def get_tool_draft(observation_id: str, tool: str):
        ws.get("observation", observation_id)
        records = [
            record
            for record in ws.list("draft", observation_id)
            if record["code"] == f"tool:{tool}:{observation_id}"
        ]
        return {"state": records[0]["data"]["state"]} if records else None

    @api.put(PREFIX + "/tool-drafts/{observation_id}/{tool}", response_model=s.ToolDraft)
    def save_tool_draft(observation_id: str, tool: str, body: s.ToolDraft):
        ws.get("observation", observation_id)
        if tool not in ("radiometric", "geometric", "registration", "atmospheric"):
            raise UserError("校正工具无效", "invalid_tool")
        key = f"tool:{tool}:{observation_id}"
        records = [record for record in ws.list("draft", observation_id) if record["code"] == key]
        if records:
            ws.update("draft", records[0]["id"], body.model_dump())
        else:
            ws.add("draft", body.model_dump() | {"code": key}, observation_id)
        return body

    @api.post(PREFIX + "/jobs", response_model=s.JobView)
    def preprocess(body: PreprocessRequest, idempotency_key: str | None = Header(default=None)):
        from .agent.repository import payload_hash
        from .services.preprocessing import submit_preprocessing

        if idempotency_key and (len(idempotency_key) > 128 or not idempotency_key.strip()):
            raise UserError("任务请求编号无效", "invalid_operation_key")
        return submit_preprocessing(
            ws, jobs, access, plots, body,
            operation_key="classic:" + idempotency_key if idempotency_key else None,
            request_hash=payload_hash(body.model_dump()) if idempotency_key else None,
        )

    @api.get(PREFIX + "/jobs", response_model=list[s.JobView])
    def get_jobs() -> list:
        return jobs.list()

    @api.get(PREFIX + "/jobs/snapshot", response_model=s.JobSnapshot)
    def job_snapshot() -> dict:
        with ws.lock:
            return {
                "path": str(ws.require()),
                "workspace_epoch": ws.epoch,
                "cursor": ws.event_cursor(),
                "jobs": jobs.list(),
            }

    @api.post(PREFIX + "/jobs/{identifier}:cancel", response_model=s.JobView)
    def cancel_job(identifier: str) -> dict:
        return jobs.cancel(identifier)

    @api.get(PREFIX + "/events")
    async def stream_events(
        request: Request, last_event_id: str = Header(default="0"), workspace_epoch: str | None = None,
    ):
        request_scope = request.headers.get("X-Agent-Scope")
        selected_events = events
        if request_scope in ("home", "bot"):
            home_workspace.ensure()
            selected_events = home_events
        elif request_scope == "modelops":
            modelops_workspace.ensure()
            selected_events = modelops_events
        source_workspace = selected_events.source() or selected_events.workspace or ws
        initial_epoch = workspace_epoch or source_workspace.epoch

        async def stream():
            sequence = int(last_event_id) if last_event_id.isdigit() else 0
            while not await request.is_disconnected():
                current_source = selected_events.source() or selected_events.workspace or ws
                if current_source is not source_workspace or source_workspace.epoch != initial_epoch:
                    yield 'event: workspace.changed\ndata: {"resnapshot":true}\n\n'
                    return
                batch = selected_events.after(sequence, include_run_frames=False)
                for item in batch:
                    sequence = item["id"]
                    if item["event"] in ("ui.chunk", "agui", "text.delta", MODEL_FRAME_PENDING):
                        # Per-run stream payloads are served by the run stream endpoints.
                        continue
                    # Legacy Classic consumes the payload directly. Agent additionally needs
                    # the stable association, projected without changing Classic's shape.
                    data = item["data"]
                    if item["event"] == "context.updated" or item["event"].startswith(
                        ("agent.", "tool.", "plan.", "text.", "subrun.", "control.", "budget.")
                    ):
                        envelope = item.get("_envelope")
                        if envelope is None:
                            continue
                        data = data | {key: value for key, value in envelope.items()
                                       if key != "payload"}
                    yield f"id: {sequence}\nevent: {item['event']}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if len(batch) == 1000:
                    # Drain replay pages without adding idle-poll latency to each page.
                    # Yield to cancellation and other streams between full pages.
                    await asyncio.sleep(0)
                    continue
                yield ": heartbeat\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    speech = SpeechRecognizer(settings)
    api.state.speech = speech

    @api.get(PREFIX + "/asr/status", response_model=AsrStatus)
    def asr_status() -> AsrStatus:
        return speech.status()

    @api.post(PREFIX + "/asr/model", response_model=AsrStatus)
    def install_asr_model() -> AsrStatus:
        return speech.install()

    @api.delete(PREFIX + "/asr/model", response_model=AsrStatus)
    def remove_asr_model() -> AsrStatus:
        return speech.remove()

    @api.post(PREFIX + "/asr/transcribe", response_model=AsrResult)
    def asr_transcribe(body: AsrRequest) -> AsrResult:
        return speech.transcribe(body)

    @api.get(PREFIX + "/settings", response_model=s.SettingsView)
    def get_settings() -> dict:
        return settings.read()

    @api.put(PREFIX + "/settings", response_model=s.SettingsView)
    def put_settings(body: s.SettingsUpdate) -> dict:
        if body.jobs is not None:
            from .resources import memory, validate_job_settings

            validate_job_settings(body.jobs.model_dump(), memory()["total_mb"])
        return settings.write(body.model_dump(exclude_none=True))

    @api.get(PREFIX + "/system/resources", response_model=s.SystemResources)
    def system_resources() -> dict:
        from .resources import job_cache_budget

        budget = job_cache_budget(settings.read(), jobs.cpu_slots)
        return {
            "total_mb": budget["total_mb"],
            "available_mb": budget["available_mb"],
            "cpu_slots": jobs.cpu_slots,
            "auto_cache_mb": budget["auto_mb"],
            "effective_cache_mb": budget["mb"],
            "mode": budget["mode"],
            "env_override": budget["env_override"],
        }

    @api.get(PREFIX + "/system/telemetry", response_model=s.SystemTelemetry)
    async def system_telemetry() -> dict:
        def _collect() -> dict:
            return telemetry_sampler.sample(
                ws.path,
                cuda_available=bool(gpu_info().get("available", False)),
            )

        return await asyncio.to_thread(_collect)

    @api.get(PREFIX + "/view-state", response_model=s.ViewState)
    def view_state() -> dict:
        records = ws.list("view_state")
        return records[0]["data"] if records else s.ViewState().model_dump()

    @api.get(PREFIX + "/workspace/bootstrap", response_model=s.WorkspaceBootstrap)
    def workspace_bootstrap() -> dict:
        from .services.presentation import preview_dataset

        with ws.lock:
            workspace = ws.view()
            opened = bool(workspace["path"])
            state = view_state() if opened else s.ViewState().model_dump()
            ordered_observations = observations() if opened else []
            identifier = state.get("observation_id", "")
            has_observation = any(item["id"] == identifier for item in ordered_observations)
            active_datasets = datasets(identifier) if has_observation else []
            return workspace | {
                "cursor": ws.event_cursor() if opened else 0,
                "experiments": experiments() if opened else [],
                "observations": ordered_observations,
                "sensors": sensors() if opened else [],
                "view_state": state,
                "fields": ws.list("field", identifier) if has_observation else [],
                "datasets": active_datasets,
                "preview_dataset_id": preview_dataset(active_datasets),
            }

    @api.put(PREFIX + "/view-state", response_model=s.ViewState)
    def save_view_state(body: s.ViewState) -> dict:
        if body.observation_id:
            ws.get("observation", body.observation_id)
        records = ws.list("view_state")
        if records:
            return ws.update("view_state", records[0]["id"], body.model_dump())["data"]
        return ws.add("view_state", body.model_dump())["data"]

    @api.get(PREFIX + "/districts", response_model=list[s.District])
    def districts() -> list:
        return json.loads(
            (Path(__file__).parents[2] / "resources/seed/districts.json").read_text("utf-8")
        )

    @api.get(PREFIX + "/about", response_model=s.About)
    def about() -> dict:
        return {"version": "0.3.0"}

    @api.get(PREFIX + "/plot-fields", response_model=list[s.PlotFieldInput])
    def plot_fields() -> list:
        return [row["data"] for row in ws.list("plot_field_def")]

    @api.post(PREFIX + "/plot-fields", response_model=s.PlotFieldInput)
    def add_plot_field(body: s.PlotFieldInput) -> dict:
        reserved = {
            "plot_code",
            "plot_seq",
            "field_id",
            "area_m2",
            "bbox",
            "centroid_lon",
            "centroid_lat",
            "region_code",
            "source",
            "confidence",
            "name",
            "variety",
        }
        if body.key in reserved or any(
            item["data"]["key"] == body.key for item in ws.list("plot_field_def")
        ):
            raise UserError("字段名已存在或为系统字段", "reserved_field")
        if body.type == "enum" and not body.enumeration:
            raise UserError("枚举字段至少需要一个值", "empty_enumeration")
        return ws.add("plot_field_def", body.model_dump())["data"]

    @api.get(PREFIX + "/logs", response_model=s.LogLines)
    def log_lines(limit: int = 200) -> dict:
        from collections import deque

        directory = settings.directory / "logs"
        paths = sorted(directory.glob("backend-*.log"))
        if not paths:
            return {"lines": [], "file": None, "directory": str(directory)}
        with paths[-1].open(encoding="utf-8", errors="replace") as stream:
            lines = list(deque(stream, maxlen=min(max(limit, 1), 5000)))
        return {"lines": lines, "file": paths[-1].name, "directory": str(directory)}

    api.include_router(workflow_router(ws, jobs, plots), prefix=PREFIX)
    return api
