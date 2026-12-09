"""Control the desktop's optional, authenticated loopback MCP listener."""

from __future__ import annotations

import asyncio
import os
import secrets
import socket
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

import uvicorn
from loguru import logger
from pydantic import BaseModel, Field, ValidationError
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from .agent.credentials import (
    _dpapi,
    credential_path,
    read_credential,
    write_credential,
    write_local_file,
)
from .agent.ui import BearerProtectedApp
from .core import Settings, UserError
from .schemas import StrictModel

DEFAULT_PORT = 17654
BIND_HOST = "127.0.0.1"
SETTINGS_KEY = "local_mcp_server"
CREDENTIAL_REF = "local-mcp-server"
RequestFence = Callable[[str], AbstractContextManager[Response | None]]


class MCPServerUpdate(StrictModel):
    enabled: bool
    port: int = Field(ge=1024, le=65535)


class MCPServerStatus(BaseModel):
    enabled: bool
    running: bool
    port: int
    url: str | None
    access_token: str | None = Field(repr=False)
    error: str | None


class _EmbeddedServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config):
        super().__init__(config)
        self.ready = asyncio.Event()

    def capture_signals(self):
        # The desktop backend owns process signals, including during app shutdown.
        return nullcontext()

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        self.ready.set()


class _LoopbackMCPApp:
    def __init__(self, app: ASGIApp, token: str, port: int, fence: RequestFence):
        self.app = app
        self.fence = fence
        self.protected = BearerProtectedApp(self._dispatch, token)
        self.hosts = {f"{host}:{port}".encode() for host in (BIND_HOST, "localhost")}
        self.origins = {b"http://" + host for host in self.hosts}

    async def _dispatch(self, scope: Scope, receive: Receive, send: Send) -> None:
        with self.fence(scope["method"]) as blocked:
            await (blocked if blocked is not None else self.app)(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["path"] not in {"/mcp", "/mcp/"}:
            return await Response(status_code=404)(scope, receive, send)
        hosts = [value.lower() for key, value in scope["headers"] if key == b"host"]
        origins = [value.lower() for key, value in scope["headers"] if key == b"origin"]
        if (len(hosts) != 1 or hosts[0] not in self.hosts or len(origins) > 1
                or (origins and origins[0] not in self.origins)):
            return await Response(status_code=403)(scope, receive, send)
        # Share the same lazy SDK app and lifespan with the development bridge.
        scope = {**scope, "path": "/", "raw_path": b"/"}
        return await self.protected(scope, receive, send)


class MCPServerSettings:
    def __init__(self, settings: Settings, app: ASGIApp, fence: RequestFence):
        self.settings = settings
        self.app = app
        self.fence = fence
        self.lock = asyncio.Lock()
        try:
            self.config = MCPServerUpdate.model_validate(settings.read().get(SETTINGS_KEY))
        except ValidationError:
            self.config = MCPServerUpdate(enabled=False, port=DEFAULT_PORT)
        self.error: str | None = None
        self._server: _EmbeddedServer | None = None
        self._task: asyncio.Task | None = None
        self._token: str | None = None

    @property
    def running(self) -> bool:
        return bool(self._server and self._server.started and not self._server.should_exit
                    and self._task and not self._task.done())

    def _status(self) -> MCPServerStatus:
        running = self.running
        return MCPServerStatus(
            enabled=self.config.enabled,
            running=running,
            port=self.config.port,
            url=f"http://{BIND_HOST}:{self.config.port}/mcp" if running else None,
            access_token=self._token if running else None,
            error=(self.error or ("MCP Server 未能运行，请重试" if self.config.enabled else None))
            if not running else None,
        )

    async def snapshot(self) -> MCPServerStatus:
        async with self.lock:
            return self._status()

    async def start(self) -> None:
        async with self.lock:
            await self._start()

    async def stop(self) -> None:
        async with self.lock:
            await self._stop()

    async def update(self, request: MCPServerUpdate) -> MCPServerStatus:
        async with self.lock:
            if self.config != request:
                try:
                    self.settings.write({SETTINGS_KEY: request.model_dump()})
                except OSError:
                    raise UserError("无法保存 MCP Server 设置", "mcp_settings_unavailable", 409) from None
                self.config = request
                await self._stop()
            if request.enabled and not self.running:
                await self._start()
            if not request.enabled:
                self.error = None
            return self._status()

    def _credential(self) -> str:
        current = read_credential(self.settings, CREDENTIAL_REF)
        if current:
            return current
        token = secrets.token_urlsafe(32)
        if os.name == "nt":
            write_local_file(credential_path(self.settings, CREDENTIAL_REF), _dpapi(token.encode(), True))
        else:
            write_credential(self.settings, CREDENTIAL_REF, token)
        return token

    async def _start(self) -> None:
        if not self.config.enabled or self.running:
            return
        self.error = None
        port = self.config.port
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((BIND_HOST, port))
        except OSError:
            listener.close()
            self.error = f"端口 {port} 不可用，请更换端口后重试"
            return
        try:
            token = self._credential()
        except (OSError, UserError):
            listener.close()
            self.error = "无法保存 MCP Server 访问令牌"
            return

        server = _EmbeddedServer(uvicorn.Config(
            _LoopbackMCPApp(self.app, token, port, self.fence),
            host=BIND_HOST,
            port=port,
            lifespan="off",
            ws="none",
            proxy_headers=False,
            access_log=False,
            log_config=None,
            timeout_graceful_shutdown=1,
        ))

        async def serve() -> None:
            try:
                await server.serve(sockets=[listener])
            except (Exception, SystemExit) as error:
                logger.warning("MCP listener failed ({})", type(error).__name__)
            finally:
                for acceptor in getattr(server, "servers", []):
                    acceptor.close()
                listener.close()
                server.ready.set()

        self._token = token
        self._server = server
        self._task = asyncio.create_task(serve(), name="mcp-loopback-listener")
        try:
            await asyncio.wait_for(server.ready.wait(), timeout=3)
        except TimeoutError:
            await self._stop()
        except asyncio.CancelledError:
            await self._stop()
            raise
        if not self.running:
            self.error = "MCP Server 未能启动，请重试"

    async def _stop(self) -> None:
        server, task = self._server, self._task
        self._server = self._task = self._token = None
        if server is not None:
            server.should_exit = True
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=3)
            except TimeoutError:
                logger.warning("MCP listener shutdown timed out")

    async def bridge(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self.running:
            state = "unavailable" if self.config.enabled else "disabled"
            title = "MCP Server 未运行" if self.config.enabled else "MCP Server 已关闭"
            response = JSONResponse(
                {"title": title, "code": f"mcp_server_{state}", "status": 503},
                status_code=503,
                headers={"X-YZPT-MCP-Status": state},
            )
            return await response(scope, receive, send)
        return await self.app(scope, receive, send)
