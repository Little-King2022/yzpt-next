from __future__ import annotations

from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse

from .artifacts import ArtifactPreview, ArtifactView, artifact_preview, artifact_view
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
from .models import (
    AgentConfigView,
    AgentContinue,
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
from .proposals import (
    HandoffRequest,
    HandoffView,
    PlotContext,
    ProposalAction,
    ProposalCreate,
    Proposals,
    ProposalView,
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
    proposals = Proposals(runtime.ws, runtime.plots)
    library = ToolLibrary(runtime)

    @router.get("/library", response_model=LibraryView)
    def library_entries():
        return LibraryView(entries=library.entries(), workspace_id=runtime.ws.binding()["workspace_id"])

    @router.get("/library/entries/{entry_id}", response_model=LibraryEntry)
    def library_entry(entry_id: str):
        return library.get(entry_id)

    @router.post("/library/entries/{entry_id}/change", response_model=LibraryView)
    def library_change(entry_id: str, body: LibraryChange):
        library.change(entry_id, body)
        return library_entries()

    @router.post("/library/scripts", response_model=LibraryEntry)
    async def library_script(body: LibraryScriptSave):
        return await library.save_script(body)

    @router.post("/library/skills", response_model=LibraryEntry)
    def library_skill(body: LibrarySkillSave):
        return library.save_skill(body)

    @router.post("/library/mcp", response_model=LibraryEntry)
    def library_mcp(body: LibraryMCPSave):
        return library.save_mcp(body)

    @router.post("/library/entries/{entry_id}/inspect-mcp", response_model=list[dict])
    async def library_mcp_tools(entry_id: str):
        return await library.inspect_mcp(entry_id)

    @router.get("/plot-context/{observation_id}", response_model=PlotContext)
    def plot_context(observation_id: str):
        return proposals.context(observation_id)

    @router.post("/proposals", response_model=ProposalView)
    def create_proposal(body: ProposalCreate):
        return proposals.create(body)

    @router.get("/proposals/{proposal_id}", response_model=ProposalView)
    def get_proposal(proposal_id: str):
        return proposals.get(proposal_id)

    @router.post("/proposals/{proposal_id}:apply", response_model=ProposalView)
    def apply_proposal(proposal_id: str, body: ProposalAction):
        return proposals.apply(proposal_id, body.expected_version, actor="human")

    @router.post("/proposals/{proposal_id}:reject", response_model=ProposalView)
    def reject_proposal(proposal_id: str, body: ProposalAction):
        return proposals.reject(proposal_id, body.expected_version)

    @router.post("/proposals/{proposal_id}:rebase", response_model=ProposalView)
    def rebase_proposal(proposal_id: str, body: ProposalAction):
        return proposals.rebase(proposal_id, body)

    @router.post("/runs/{run_id}/handoff", response_model=HandoffView)
    async def handoff(run_id: str, body: HandoffRequest):
        result = proposals.handoff(run_id, body)
        run = runtime.repository.get_run(run_id)
        if body.action == "takeover" and run["status"] in {"queued", "running", "waiting_job"}:
            runtime.control(run_id, "handoff-pause-" + body.request_id, "pause")
        return result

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
        return runtime.continue_run(run_id, body.request_id,
                                    budget=body.budget.model_dump() if body.budget else None)

    @router.post("/runs/{run_id}/inputs", response_model=AgentRunView, status_code=202)
    async def add_input(run_id: str, body: AgentInput):
        return runtime.add_input(run_id, body.request_id, body.prompt, body.new_intent)

    return router
