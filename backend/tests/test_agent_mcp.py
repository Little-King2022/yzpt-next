import asyncio
import json
import socket
import sys
import threading
import time

import pytest
import rasterio
import uvicorn
from mcp import Client
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from test_preprocess import source as source

from app.agent.mcp import MCPConnection, create_mcp_server, mcp_client_toolsets
from app.core import UserError
from app.plots import Plots


@pytest.fixture
def mcp_http(client):
    state = client.app.state
    server = create_mcp_server(state.workspace, state.jobs, state.access, Plots(state.workspace))
    application = server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    address = f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"
    http_server = uvicorn.Server(uvicorn.Config(application, log_level="error", lifespan="on"))
    thread = threading.Thread(target=http_server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not http_server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert http_server.started
    yield address
    http_server.should_exit = True
    thread.join(timeout=10)
    listener.close()
    assert not thread.is_alive()


def test_library_discovers_real_mcp_metadata_without_running_tools(client, mcp_http):
    saved = client.post('/api/v1/agent/library/mcp', json={
        'connection': {'id': 'library_discovery', 'url': mcp_http, 'enabled': False},
    })
    assert saved.status_code == 200, saved.text
    response = client.post('/api/v1/agent/library/entries/mcp:library_discovery/inspect-mcp')
    assert response.status_code == 200, response.text
    assert any(item['name'] == 'read_workspace_context' and item['input_schema'] for item in response.json())
    assert not client.app.state.jobs.list()
    assert not client.app.state.agent_runtime.settings.read()['agent_mcp_connections'][0]['enabled']


def test_real_mcp_sdk_discovers_reads_and_submits_job(client, observation, mcp_http):
    async def scenario():
        async with Client(mcp_http) as remote:
            listing = await remote.list_tools()
            names = {tool.name for tool in listing.tools}
            assert {
                "read_observation",
                "submit_preprocessing",
                "submit_native_job",
                "read_job",
                "list_cv_models",
                "list_modelling_tasks",
                "cv_runtime_status",
                "create_modelling_task",
                "inspect_cv_dataset_source",
                "read_cv_dataset_overview",
                "create_cv_snapshot",
                "create_cv_split",
                "submit_cv_training",
                "submit_cv_evaluation",
                "register_cv_model",
            } <= names
            models = (await remote.call_tool("list_cv_models")).structured_content
            assert any(item["id"] == "panicle-yolo-detect-v1" for item in models["result"])
            created_result = await remote.call_tool("create_modelling_task", {"request": {
                "name": "MCP 建模任务", "task_type": "object_detection", "classes": ["麦穗"],
            }})
            assert not created_result.is_error, created_result.content
            created = created_result.structured_content
            assert created["name"] == "MCP 建模任务"
            assert remote.session.protocol_version
            binding = (await remote.call_tool("read_workspace_binding")).structured_content
            record = await remote.call_tool(
                "read_observation",
                {
                    "observation_id": observation["observation"]["id"],
                    "binding": binding,
                },
            )
            assert not record.is_error
            assert record.structured_content["name"] == "测试观测"
            assert record.structured_content["dataset_count"] == 0
            request = {
                "request": {"run_id": "mcp-job", "script": "print('MCP真实任务')"},
                "operation_key": "real-sdk-submit",
                "binding": binding,
            }
            accepted = await remote.call_tool("submit_native_job", request)
            assert not accepted.is_error, accepted
            job_id = accepted.structured_content["id"]
            repeated = await remote.call_tool("submit_native_job", request)
            assert repeated.structured_content["id"] == job_id
            for _ in range(100):
                job = (
                    await remote.call_tool("read_job", {"job_id": job_id, "binding": binding})
                ).structured_content
                if job["state"] in {"succeeded", "failed", "cancelled"}:
                    break
                await asyncio.sleep(0.1)
            assert job["state"] == "succeeded", job
            artifacts = (
                await remote.call_tool("list_artifacts", {"job_id": job_id, "binding": binding})
            ).structured_content
            # Non-object outputs use the SDK's generated result wrapper.
            references = artifacts.get("result", []) if isinstance(artifacts, dict) else artifacts
            assert references and all(item["sha256"] for item in references)
            stale = await remote.call_tool(
                "read_job",
                {
                    "job_id": job_id,
                    "binding": binding | {"workspace_epoch": "stale"},
                },
            )
            assert stale.is_error
            assert "workspace_changed" in stale.content[0].text

    asyncio.run(scenario())


def test_pydantic_mcp_client_toolset_calls_real_server(mcp_http, observation):
    calls = []

    def model(messages, info):
        if not calls:
            names = {tool.name for tool in info.function_tools}
            name = "mcp_shared_read_workspace_context"
            assert name in names
            calls.append(name)
            return ModelResponse(parts=[ToolCallPart(name, {})])
        return ModelResponse(parts=[TextPart("已读取真实项目")])

    async def scenario():
        toolsets = mcp_client_toolsets(
            [
                MCPConnection(
                    id="shared",
                    enabled=True,
                    url=mcp_http,
                )
            ]
        )
        agent = Agent(FunctionModel(model), toolsets=toolsets)
        async with agent:
            result = await agent.run("读取项目")
        assert result.output == "已读取真实项目"
        assert any("测试观测" in str(message) for message in result.all_messages())

    asyncio.run(scenario())


def test_mcp_preprocessing_shares_real_domain_job(client, observation, source, mcp_http):
    async def scenario():
        async with Client(mcp_http) as remote:
            binding = (await remote.call_tool("read_workspace_binding")).structured_content
            summary = (
                await remote.call_tool(
                    "read_observation",
                    {
                        "binding": binding,
                        "observation_id": observation["observation"]["id"],
                    },
                )
            ).structured_content
            versions = {dataset["id"]: dataset["revision"] for dataset in summary["datasets"]}
            request = {
                "binding": binding,
                "operation_key": "resample-real",
                "observation_revision": summary["revision"],
                "dataset_revisions": versions,
                "request": {
                    "type": "preprocess",
                    "params": {
                        "tool": "resample",
                        "observation_id": summary["id"],
                        "inputs": [{"dataset_id": source["id"]}],
                        "resolution": 2,
                    },
                },
            }
            rejected = await remote.call_tool(
                "submit_preprocessing",
                request
                | {
                    "dataset_revisions": {source["id"]: "stale"},
                },
            )
            assert rejected.is_error and "revision_conflict" in rejected.content[0].text
            accepted = await remote.call_tool("submit_preprocessing", request)
            assert not accepted.is_error, accepted
            job_id = accepted.structured_content["id"]
            for _ in range(200):
                job = (
                    await remote.call_tool("read_job", {"job_id": job_id, "binding": binding})
                ).structured_content
                if job["state"] in {"succeeded", "failed", "cancelled"}:
                    break
                await asyncio.sleep(0.1)
            assert job["state"] == "succeeded", job
            retry = await remote.call_tool("submit_preprocessing", request)
            assert retry.structured_content["id"] == job_id
            dataset = job["result"]["datasets"][0]
            with rasterio.open(
                client.app.state.workspace.require() / dataset["path_rel"]
            ) as raster:
                assert raster.width == raster.height == 512
                assert raster.read(2, window=((100, 101), (100, 101)))[0, 0] == 2000
            assert job["result"]["artifact_ids"]

    asyncio.run(scenario())


def test_mcp_connections_are_explicit_and_credentials_stay_backend(monkeypatch):
    disabled = MCPConnection(id="disabled", url="https://example.invalid/mcp")
    assert not mcp_client_toolsets([disabled])
    monkeypatch.delenv("YZPT_MCP_SERVICE_TOKEN", raising=False)
    connection = MCPConnection(
        id="remote",
        enabled=True,
        url="https://example.invalid/mcp",
        credential_ref="YZPT_MCP_SERVICE_TOKEN",
    )
    with pytest.raises(UserError) as missing:
        mcp_client_toolsets([connection])
    assert missing.value.code == "mcp_credential_missing"
    monkeypatch.setenv("YZPT_MCP_SERVICE_TOKEN", "server-only-secret")
    assert len(mcp_client_toolsets([connection])) == 1
    assert "server-only-secret" not in connection.model_dump_json()
    with pytest.raises(ValueError):
        MCPConnection(id="embedded", url="https://user:secret@example.invalid/mcp")
    with pytest.raises(ValueError):
        MCPConnection(
            id="agent-key", url="https://example.invalid/mcp", credential_ref="YZPT_AGENT_API_KEY"
        )


def test_stdio_mcp_uses_managed_interpreter_and_does_not_inherit_model_key(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_AGENT_API_KEY", "must-not-leak")
    script = tmp_path / "中文 MCP服务.py"
    evidence = tmp_path / "stdio-evidence.json"
    script.write_text(
        """import json, os, sys
from pathlib import Path
from mcp.server import MCPServer
Path(sys.argv[1]).write_text(json.dumps({'pid': os.getpid(), 'secret': os.getenv('YZPT_AGENT_API_KEY')}))
server = MCPServer('native-test')
@server.tool()
def read_native_version() -> str:
    return sys.version
server.run()
""",
        encoding="utf-8",
    )

    def model(messages, info):
        if len(messages) == 1:
            return ModelResponse(parts=[ToolCallPart("mcp_native_read_native_version", {})])
        return ModelResponse(parts=[TextPart("ok")])

    async def scenario():
        toolsets = mcp_client_toolsets(
            [
                MCPConnection(
                    id="native",
                    enabled=True,
                    transport="stdio",
                    command=sys.executable,
                    args=[str(script), str(evidence)],
                    cwd=str(tmp_path),
                )
            ]
        )
        agent = Agent(FunctionModel(model), toolsets=toolsets)
        async with agent:
            result = await agent.run("读取原生版本")
        assert "3.11." in str(result.all_messages())

    asyncio.run(scenario())
    record = json.loads(evidence.read_text("utf-8"))
    assert record["secret"] is None
    import psutil

    deadline = time.monotonic() + 5
    while psutil.pid_exists(record["pid"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not psutil.pid_exists(record["pid"])
