from __future__ import annotations

from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse

from .artifacts import ArtifactPreview, ArtifactView, artifact_preview, artifact_view
from .mcp import MCPConnection
from .models import (
    AgentConfigView,
    AgentControl,
    AgentControlView,
    AgentEventView,
    AgentInput,
    AgentModelConfig,
    AgentRunCreate,
    AgentRunView,
    AgentSessionUpdate,
    AgentSessionView,
    AgentSnapshot,
)
from .runtime import AgentRuntimeService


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
    router = APIRouter(prefix="/api/v1/agent", tags=["agent"])

    @router.get("/config", response_model=AgentConfigView)
    def config():
        return runtime.config.view()

    @router.put("/config", response_model=AgentConfigView)
    def update_config(body: AgentModelConfig):
        return runtime.config.write(body)

    @router.get("/snapshot", response_model=AgentSnapshot)
    def snapshot():
        return runtime.snapshot()

    @router.get("/sessions", response_model=list[AgentSessionView])
    def sessions():
        return runtime.repository.list_sessions()

    @router.put("/sessions/{session_id}", response_model=AgentSessionView)
    def rename_session(session_id: str, body: AgentSessionUpdate):
        return runtime.repository.rename_session(session_id, body.title)

    @router.get("/mcp-connections", response_model=list[MCPConnection])
    def mcp_connections():
        return runtime.settings.read().get("agent_mcp_connections", [])

    @router.put("/mcp-connections", response_model=list[MCPConnection])
    def update_mcp_connections(body: list[MCPConnection]):
        values = [item.model_dump(mode="json") for item in body]
        runtime.settings.write({"agent_mcp_connections": values})
        return values

    @router.get("/artifacts/{artifact_id}", response_model=ArtifactView)
    def artifact(artifact_id: str):
        return artifact_view(runtime.ws, artifact_id)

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
    async def continue_run(run_id: str, body: AgentControl):
        return runtime.continue_run(run_id, body.request_id)

    @router.post("/runs/{run_id}/inputs", response_model=AgentRunView, status_code=202)
    async def add_input(run_id: str, body: AgentInput):
        return runtime.add_input(run_id, body.request_id, body.prompt, body.new_intent)

    return router
