"""MCP transports project the existing local services; no extra workspace is opened."""

from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset

from ..capabilities.context import ObservationRef, WorkspaceContext
from ..core import Access, UserError
from ..db import Workspace
from ..jobs import Jobs
from ..plots import Plots
from ..preprocess.tools import Request as PreprocessRequest
from ..schemas import JobView
from ..services.observations import ObservationSummary, list_observations, observation_summary
from ..services.preprocessing import submit_preprocessing as shared_submit_preprocessing
from .native import NativeExecutionRequest, native_environment
from .private_paths import is_private_artifact_record
from .repository import payload_hash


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
    from fastmcp.client.transports import StdioTransport

    if len({connection.id for connection in connections}) != len(connections):
        raise UserError("MCP 连接名称重复", "mcp_duplicate_connection")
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


def _expected_errors(function):
    @functools.wraps(function)
    def invoke(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except UserError as error:
            raise ToolError(
                json.dumps(
                    {
                        "status": "error",
                        "code": error.code,
                        "message": error.title,
                    },
                    ensure_ascii=False,
                )
            ) from error

    return invoke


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
    workspace: Workspace,
    jobs: Jobs,
    access: Access,
    plots: Plots,
) -> MCPServer:
    server = MCPServer(
        "yzpt-next",
        version="0.3.0",
        title="育种表型领域能力",
        instructions="Use saved object revisions and persistent Job references. "
        "Metadata is bounded; raster pixels remain local. Tools share Classic services.",
    )

    def check_binding(binding: MCPWorkspaceBinding) -> None:
        actual = workspace.binding()
        if (
            binding.workspace_id != actual["workspace_id"]
            or binding.workspace_epoch != actual["workspace_epoch"]
        ):
            raise UserError("项目上下文已改变", "workspace_changed", 409)

    def check_operation_key(key: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
            raise UserError("操作编号无效", "invalid_operation_key")
        return "mcp:" + key

    @server.tool()
    @_expected_errors
    def discover_capabilities() -> list[dict]:
        """Discover implemented capabilities exposed by this domain MCP adapter."""
        from ..capabilities.compute import capability_catalog

        exposed = {"read_observation", "submit_preprocessing", "submit_native_job"}
        return [item.model_dump() for item in capability_catalog() if item.capability_id in exposed]

    @server.tool()
    @_expected_errors
    def read_workspace_binding() -> MCPWorkspaceBinding:
        """Read persistent workspace identity and the current open-lifecycle epoch."""
        return MCPWorkspaceBinding.model_validate(workspace.binding())

    @server.tool()
    @_expected_errors
    def read_workspace_context(offset: int = 0) -> WorkspaceContext:
        """Read bounded saved observation references, without raster pixels."""
        with workspace.lock:
            project = workspace.list("project")[0]
            observations = list_observations(workspace)
            start = max(offset, 0)
            page = observations[start : start + 50]
            return WorkspaceContext(
                project_id=project["id"],
                project_name=project["name"],
                observation_id=None,
                observations=[
                    ObservationRef(
                        id=item["id"],
                        name=item["name"],
                        experiment_id=item["parent_id"],
                        revision=item["updated_at"],
                    )
                    for item in page
                ],
                observation_count=len(observations),
                next_offset=start + len(page) if start + len(page) < len(observations) else None,
            )

    @server.tool()
    @_expected_errors
    def read_observation(
        observation_id: str,
        binding: MCPWorkspaceBinding,
        offset: int = 0,
    ) -> ObservationSummary:
        """Read saved observation, dataset revisions, bands and CRS; never pixel arrays."""
        with workspace.lock:
            check_binding(binding)
            return observation_summary(workspace, observation_id, max(offset, 0))

    @server.tool()
    @_expected_errors
    def submit_preprocessing(
        request: PreprocessRequest,
        binding: MCPWorkspaceBinding,
        operation_key: str,
        observation_revision: str,
        dataset_revisions: dict[str, str],
        plot_revision: int | None = None,
    ) -> JobView:
        """Submit real preprocessing using Classic's service and idempotent intent key."""
        with workspace.lock:
            check_binding(binding)
            digest = payload_hash(
                {
                    "request": request.model_dump(),
                    "observation_revision": observation_revision,
                    "dataset_revisions": dataset_revisions,
                    "plot_revision": plot_revision,
                }
            )
            result = shared_submit_preprocessing(
                workspace,
                jobs,
                access,
                plots,
                request,
                operation_key=check_operation_key(operation_key),
                request_hash=digest,
                observation_revision=observation_revision,
                dataset_revisions=dataset_revisions,
                plot_revision=plot_revision,
            )
            return JobView.model_validate(result)

    @server.tool()
    @_expected_errors
    def submit_native_job(
        request: NativeExecutionRequest,
        binding: MCPWorkspaceBinding,
        operation_key: str,
    ) -> JobView:
        """Create a managed native Job with an explicit runtime limit and durable logs."""
        with workspace.lock:
            check_binding(binding)
            if request.job_id or request.parent_run_id:
                raise UserError("原生任务归属由任务系统分配", "invalid_job_owner")
            return JobView.model_validate(
                jobs.submit(
                    "native_exec",
                    "原生执行",
                    request.model_dump(exclude_none=True),
                    operation_key=check_operation_key(operation_key),
                )
            )

    @server.tool()
    @_expected_errors
    def read_job(job_id: str, binding: MCPWorkspaceBinding) -> JobView:
        """Read authoritative persistent Job state and registered result references."""
        with workspace.lock:
            check_binding(binding)
            return JobView.model_validate(workspace.get("job", job_id)["data"])

    @server.tool()
    @_expected_errors
    def cancel_job(job_id: str, binding: MCPWorkspaceBinding) -> JobView:
        """Request cancellation; terminal state is returned only after process cleanup."""
        with workspace.lock:
            check_binding(binding)
            return JobView.model_validate(jobs.cancel(job_id))

    @server.tool()
    @_expected_errors
    def list_artifacts(job_id: str, binding: MCPWorkspaceBinding) -> list[MCPArtifactRef]:
        """Read bounded registered artifact references, hashes and validation status."""
        with workspace.lock:
            check_binding(binding)
            workspace.get("job", job_id)
            return [
                MCPArtifactRef.model_validate(item["data"])
                for item in workspace.list("artifact", job_id)[:100]
                if not is_private_artifact_record(workspace.require(), item)
            ]

    return server
