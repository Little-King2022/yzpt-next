"""Cold MCP tool discovery and on-demand forwarding to the user's running desktop."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import httpx2
from filelock import FileLock, Timeout
from mcp import Client, types
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .mcp_discovery import ROOT, Endpoint, desktop_profile, process_alive, read_endpoint

STARTUP_TIMEOUT = 75


class DesktopUnavailable(Exception):
    """The request could not reach a compatible desktop."""

    def __init__(self, message: str, code: str = "desktop_unavailable") -> None:
        super().__init__(message)
        self.code = code


def desktop_node() -> str:
    node = (
        os.environ.get("YZPT_MCP_BRIDGE_NODE")
        or os.environ.get("YZPT_WORKBUDDY_NODE")
        or shutil.which("node")
    )
    if not node or not Path(node).is_absolute() or not Path(node).is_file():
        raise DesktopUnavailable("找不到 Node.js，请检查 MCP 连接器环境")
    return node


def run_desktop(profile: Path, node: str) -> subprocess.Popen:
    desktop = ROOT / "apps/desktop"
    cli = desktop / "node_modules/electron-vite/bin/electron-vite.js"
    if not cli.is_file():
        raise DesktopUnavailable("固定工作树缺少桌面依赖，请检查 MCP 连接器环境")
    logs = profile / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    for name in ("ELECTRON_RUN_AS_NODE", "ELECTRON_RENDERER_URL", "NODE_OPTIONS"):
        env.pop(name, None)
    env["YZPT_USER_DATA"] = str(profile)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with (logs / "mcp-bridge-desktop.log").open("ab") as log:
        return subprocess.Popen(
            [node, str(cli), "dev"], cwd=desktop, env=env, stdin=subprocess.DEVNULL,
            stdout=log, stderr=log, creationflags=flags, start_new_session=os.name != "nt",
        )


def start_desktop(profile: Path) -> subprocess.Popen | None:
    node = desktop_node()
    if os.name != "nt":
        return run_desktop(profile, node)

    # On Windows an MCP client may kill its entire Job Object on disconnect. Launch through
    # the interactive Explorer shell like an ordinary desktop shortcut, so independent
    # scientific jobs continue even after the client closes its stdio connector.
    import pythoncom
    from win32com.client import Dispatch

    shortcut = profile / "mcp-bridge-desktop.lnk"
    arguments = ["-I", "-X", "utf8", str(ROOT / "backend/mcp_server.py"),
                 "--launch-desktop", str(profile), node]
    pythoncom.CoInitialize()
    try:
        link = Dispatch("WScript.Shell").CreateShortcut(str(shortcut))
        link.TargetPath = str(Path(sys.executable).with_name("pythonw.exe"))
        link.Arguments = subprocess.list2cmdline(arguments)
        link.WorkingDirectory = str(ROOT / "backend")
        link.Save()
        del link
    finally:
        pythoncom.CoUninitialize()
    subprocess.Popen(
        [str(Path(os.environ["SystemRoot"]) / "explorer.exe"), str(shortcut)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return None


def active_endpoint(profile: Path) -> tuple[Endpoint | None, bool]:
    endpoint = read_endpoint(profile)
    if endpoint is None or not process_alive(endpoint.desktop_pid, endpoint.desktop_created):
        return None, False
    if Path(endpoint.root) != ROOT:
        raise DesktopUnavailable("当前 yzpt 来自其他工作树，请退出该实例后再连接固定工作树")
    if not process_alive(endpoint.backend_pid, endpoint.backend_created):
        return None, True
    return endpoint, True


def ensure_endpoint(profile: Path) -> Endpoint:
    endpoint, _ = active_endpoint(profile)
    if endpoint:
        return endpoint
    profile.mkdir(parents=True, exist_ok=True)
    # Concurrent MCP client sessions must not start two Vite processes in one working tree.
    lock = FileLock(str(profile / "mcp-bridge.start.lock"))
    deadline = time.monotonic() + STARTUP_TIMEOUT
    try:
        with lock.acquire(timeout=STARTUP_TIMEOUT):
            child = None
            started = False
            while time.monotonic() < deadline:
                endpoint, desktop_alive = active_endpoint(profile)
                if endpoint:
                    return endpoint
                if not started and not desktop_alive:
                    child = start_desktop(profile)
                    started = True
                if child is not None and child.poll() is not None:
                    raise DesktopUnavailable("固定工作树桌面未启动，请检查已有 yzpt 实例和 mcp-bridge-desktop.log")
                time.sleep(0.2)
    except Timeout:
        pass
    raise DesktopUnavailable("等待 yzpt 桌面就绪超时，请检查已有实例及 mcp-bridge-desktop.log")


@asynccontextmanager
async def desktop_client(profile: Path):
    # Never send an application call until MCP initialization succeeds. A backend can rotate
    # between reading the descriptor and connecting, or still be restoring the project.
    deadline = time.monotonic() + STARTUP_TIMEOUT
    while True:
        try:
            endpoint = await asyncio.to_thread(ensure_endpoint, profile)
        except DesktopUnavailable:
            raise
        except Exception as error:
            raise DesktopUnavailable("无法启动固定工作树桌面，请检查系统桌面和连接器配置") from error
        stack = AsyncExitStack()
        service_status = None

        async def record_service_status(response: httpx2.Response) -> None:
            nonlocal service_status
            if response.status_code == 503:
                service_status = response.headers.get("X-YZPT-MCP-Status")

        try:
            http = await stack.enter_async_context(httpx2.AsyncClient(
                headers={"Authorization": "Bearer " + endpoint.token}, trust_env=False,
                timeout=httpx2.Timeout(60, connect=2),
                event_hooks={"response": [record_service_status]},
            ))
            transport = streamable_http_client(endpoint.url, http_client=http, terminate_on_close=False)
            remote = await stack.enter_async_context(Client(transport, mode="legacy"))
        except Exception:
            await stack.aclose()
            if service_status == "disabled":
                raise DesktopUnavailable("MCP Server 已关闭，请在设置中开启", "mcp_server_disabled") from None
            if service_status == "unavailable":
                raise DesktopUnavailable("MCP Server 未运行，请检查设置中的服务状态", "mcp_server_unavailable") from None
            if time.monotonic() >= deadline:
                raise DesktopUnavailable("MCP Server 连接失败，请检查桌面后端状态") from None
            await asyncio.sleep(0.25)
            continue
        async with stack:
            yield remote
        return


def failure(message: str, code: str, **fields: Any) -> types.CallToolResult:
    value = json.dumps({"code": code, "message": message, **fields}, ensure_ascii=False)
    return types.CallToolResult(is_error=True, content=[types.TextContent(type="text", text=value)])


class MCPBridge:
    def __init__(self, profile: Path):
        self.profile = profile
        self.tools: dict[str, types.Tool] | None = None

    async def catalog(self) -> dict[str, types.Tool]:
        if self.tools is None:
            from .agent.mcp import create_mcp_server

            # Registration builds the same public schemas as the live endpoint. Domain
            # functions are never called here and no database or workspace is opened.
            server = create_mcp_server(None, None, None, None, external=True)
            self.tools = {tool.name: tool for tool in await server.list_tools()}
        return self.tools

    async def send(self, name: str, arguments: dict) -> types.CallToolResult:
        async with desktop_client(self.profile) as remote:
            return await remote.call_tool(name, arguments)

    async def call(self, name: str, arguments: dict) -> types.CallToolResult:
        if name not in await self.catalog():
            return failure("此连接器没有该工具", "unknown_tool")
        try:
            return await self.send(name, arguments)
        except DesktopUnavailable as error:
            return failure(str(error), error.code)
        except Exception:
            pass
        # A lost response is ambiguous, even when the HTTP client reported a timeout.
        # Reads may be repeated. A write is reconciled against its durable intent first.
        readonly = name.startswith(("read_", "list_", "preflight_")) or name == "cv_runtime_status"
        if readonly:
            try:
                return await self.send(name, arguments)
            except Exception:
                return failure("读取中断，重新连接后仍未取得结果", "desktop_unavailable")
        key = arguments.get("operation_key")
        if key:
            lookup = {"operation_key": key}
            if "binding" in arguments:
                lookup["binding"] = arguments["binding"]
            if name == "submit_phenotype_batch":
                finder = "read_phenotype_batch_by_operation_key"
            else:
                finder = "read_job_by_operation_key"
                lookup["scope"] = "project" if "binding" in arguments else "modelops"
            try:
                reconciled = await self.send(finder, lookup)
                data = reconciled.structured_content
                if data is not None and set(data) == {"result"}:
                    data = data["result"]
                if not reconciled.is_error and isinstance(data, dict) and data.get("id"):
                    # An earlier request may have used the same key with different parameters.
                    # Finding its record proves existence, but cannot attest to this submission.
                    return failure("已按操作编号找到既有记录，请核对其参数与本次提交是否一致",
                                   "operation_found_needs_review", record_id=data["id"],
                                   operation_key=key, lookup_tool=finder, lookup_arguments=lookup)
            except Exception:
                pass
            return failure("提交结果待核对，请按原操作编号查询", "operation_outcome_unknown",
                           operation_key=key, lookup_tool=finder, lookup_arguments=lookup)
        return failure("操作结果待核对，请先读取对应业务记录", "operation_outcome_unknown")


async def serve() -> None:
    bridge = MCPBridge(desktop_profile())

    async def list_tools(_context, _params):
        return types.ListToolsResult(tools=list((await bridge.catalog()).values()))

    async def call_tool(_context, params):
        return await bridge.call(params.name, params.arguments or {})

    server = Server(
        "yzpt", version="0.3.0", title="MCP Server",
        instructions=(
            "田间操作先读取当前项目绑定。模型工坊独立运行。提交计算后用对应作用域的作业编号查询成果。"
            "跨期比较按实际指标、样本数、配对关系和预检质量解释。显著性、农学性状和测量精度的结论各需相应检验或独立实测支持。"
        ),
        on_list_tools=list_tools, on_call_tool=call_tool,
    )
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main() -> None:
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    asyncio.run(serve())
