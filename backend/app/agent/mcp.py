"""Lightweight MCP configuration; execution adapters load only when used."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..core import UserError

if TYPE_CHECKING:
    from mcp.server import MCPServer
    from pydantic_ai.toolsets import AbstractToolset

    from ..core import Access
    from ..db import Workspace
    from ..jobs import Jobs
    from ..plots import Plots


class MCPConnection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,48}$")
    enabled: bool = False
    transport: Literal["streamable_http", "stdio"] = "streamable_http"
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    credential_ref: str | None = Field(default=None, pattern=r"^YZPT_MCP_[A-Z0-9_]*(KEY|TOKEN)$")
    timeout_seconds: float = Field(default=30, ge=1, le=120)

    @model_validator(mode="after")
    def validate_transport(self) -> MCPConnection:
        if self.transport == "streamable_http":
            if not self.url:
                raise ValueError("缺少 MCP 服务地址")
            parsed = urlsplit(self.url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("MCP 服务地址无效")
            if parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("MCP 地址不能包含凭据或查询参数")
            if self.command or self.args or self.cwd:
                raise ValueError("HTTP 连接不能包含原生命令")
        else:
            if not self.command or not Path(self.command).is_absolute():
                raise ValueError("MCP 原生命令须使用绝对路径")
            if Path(self.command).suffix.lower() in {".cmd", ".bat"}:
                raise ValueError("MCP 原生命令须使用可执行文件")
            if self.url:
                raise ValueError("stdio 连接不能包含服务地址")
            if self.cwd and not Path(self.cwd).is_absolute():
                raise ValueError("MCP 工作目录须使用绝对路径")
        return self


def mcp_client_toolsets(connections: list[MCPConnection]) -> list[AbstractToolset]:
    """Only explicit enabled connections enter Pydantic's own tool lifecycle."""
    if len({connection.id for connection in connections}) != len(connections):
        raise UserError("MCP 连接名称重复", "mcp_duplicate_connection")
    if not any(connection.enabled for connection in connections):
        return []

    from fastmcp.client.transports import StdioTransport
    from pydantic_ai.mcp import MCPToolset

    from .native import native_environment

    result = []
    for connection in connections:
        if not connection.enabled:
            continue
        credential = os.getenv(connection.credential_ref) if connection.credential_ref else None
        if connection.credential_ref and not credential:
            raise UserError(f"MCP 连接缺少凭据：{connection.id}", "mcp_credential_missing")
        options = {
            "id": "external-mcp-" + connection.id,
            "init_timeout": connection.timeout_seconds,
            "read_timeout": connection.timeout_seconds,
            "tool_error_behavior": "failed",
            "include_instructions": False,
        }
        if connection.transport == "streamable_http":
            toolset = MCPToolset(
                connection.url,
                headers={"Authorization": "Bearer " + credential} if credential else {},
                **options,
            )
        else:
            command = Path(connection.command or "")
            if not command.is_file() or (connection.cwd and not Path(connection.cwd).is_dir()):
                raise UserError(f"MCP 原生环境不可用：{connection.id}", "mcp_environment_missing")
            environment = native_environment()
            if credential:
                environment["MCP_AUTH_TOKEN"] = credential
            transport = StdioTransport(
                command=str(command),
                args=connection.args,
                cwd=connection.cwd,
                env=environment,
                keep_alive=False,
            )
            toolset = MCPToolset(transport, **options)
        result.append(toolset.prefixed("mcp_" + connection.id))
    return result


class MCPWorkspaceBinding(BaseModel):
    workspace_id: str
    workspace_epoch: str


class MCPArtifactRef(BaseModel):
    id: str
    job_id: str
    run_id: str | None = None
    path_rel: str | None = None
    sha256: str
    size_bytes: int
    validation_state: str
    storage: str


def create_mcp_server(
    workspace: Workspace | None,
    jobs: Jobs | None,
    access: Access | None,
    plots: Plots | None,
    *,
    workbuddy: bool = False,
) -> MCPServer:
    from .mcp_server import create_mcp_server as create

    return create(workspace, jobs, access, plots, workbuddy=workbuddy)
