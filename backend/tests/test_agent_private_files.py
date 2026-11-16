import asyncio
from types import SimpleNamespace

import pytest
from mcp import Client

from app.agent.artifacts import register_file
from app.agent.mcp import create_mcp_server
from app.agent.private_paths import PROVIDER_CONTEXT_NAME, is_private_agent_path
from app.capabilities.context import AgentDependencies
from app.capabilities.files import file_tools
from app.core import UserError, now
from app.plots import Plots


def workspace_tools(client):
    workspace = client.app.state.workspace
    deps = AgentDependencies(workspace, "private-run", None, lambda: None)
    context = SimpleNamespace(deps=deps, run_id="private-run")
    return workspace, context, {name: tool.function for name, tool in file_tools().tools.items()}


@pytest.mark.parametrize(
    "filename",
    [
        PROVIDER_CONTEXT_NAME,
        "provider-context.tmp",
        "provider-context.dpapi.tmp",
        "PROVIDER-CONTEXT.DPAPI",
    ],
)
def test_private_provider_files_are_not_listed_read_or_registered(client, filename):
    workspace, context, tools = workspace_tools(client)
    directory = workspace.require() / "results/agent/private-run"
    directory.mkdir(parents=True)
    private = directory / filename
    private.write_bytes(b"opaque-encrypted-provider-context")
    public = directory / "result.txt"
    public.write_text("公开结果", encoding="utf-8")
    listing = tools["list_files"](context, "results/agent/private-run", 0)
    assert [item["path"] for item in listing.entries] == ["results/agent/private-run/result.txt"]
    assert listing.next_offset is None
    with pytest.raises(UserError) as denied:
        tools["read_file"](context, private.relative_to(workspace.require()).as_posix(), 65536)
    assert denied.value.code == "private_agent_file"
    with pytest.raises(UserError) as registration:
        register_file(workspace, "private-run", private, "task_file")
    assert registration.value.code == "private_agent_file"
    assert not workspace.list("artifact")
    readable = tools["read_file"](
        context, public.relative_to(workspace.require()).as_posix(), 65536
    )
    assert readable.text == "公开结果"


def test_private_provider_name_cannot_be_written_by_public_file_tool(client):
    workspace, context, tools = workspace_tools(client)
    with pytest.raises(UserError) as denied:
        tools["write_file"](context, PROVIDER_CONTEXT_NAME, "not a provider snapshot")
    assert denied.value.code == "private_agent_file"
    assert not (
        workspace.require() / "results/agent/private-run/files" / PROVIDER_CONTEXT_NAME
    ).exists()
    assert not workspace.list("artifact")


def test_legacy_private_artifact_is_denied_while_public_preview_works(client):
    workspace, _, _ = workspace_tools(client)
    directory = workspace.require() / "results/agent/private-run"
    directory.mkdir(parents=True)
    private = directory / PROVIDER_CONTEXT_NAME
    private.write_bytes(b"opaque-encrypted-provider-context")
    job_id = "privacy-job"
    workspace.add(
        "job",
        {
            "id": job_id,
            "type": "native_exec",
            "title": "隐私边界测试",
            "state": "succeeded",
            "progress": 1,
            "message": "已完成",
            "params": {},
            "result": None,
            "error_code": None,
            "created_at": now(),
            "finished_at": now(),
        },
        identifier=job_id,
    )
    details = {
        "id": "legacy-private",
        "name": private.name,
        "run_id": "private-run",
        "job_id": job_id,
        "path_rel": private.relative_to(workspace.require()).as_posix(),
        "sha256": "0" * 64,
        "size_bytes": private.stat().st_size,
        "validation_state": "recorded",
        "storage": "versioned",
        "created_at": now(),
        "kind": "task_file",
    }
    workspace.add("artifact", details, parent_id=job_id, identifier=details["id"])
    for path in (
        "/api/v1/agent/artifacts/legacy-private",
        "/api/v1/agent/artifacts/legacy-private/preview",
    ):
        response = client.get(path)
        assert response.status_code == 403
        assert response.json()["code"] == "private_agent_file"
        assert "opaque-encrypted-provider-context" not in response.text
    public = directory / "output.log"
    public.write_text("公开日志", encoding="utf-8")
    artifact = register_file(workspace, "private-run", public, "stdout")
    preview = client.get(f"/api/v1/agent/artifacts/{artifact['id']}/preview")
    assert preview.status_code == 200
    assert preview.json()["text"] == "公开日志"
    snapshot = client.get("/api/v1/agent/snapshot")
    assert snapshot.status_code == 200
    ids = {item["id"] for item in snapshot.json()["artifacts"]}
    assert details["id"] not in ids and artifact["id"] in ids

    async def check_mcp_listing():
        state = client.app.state
        server = create_mcp_server(workspace, state.jobs, state.access, Plots(workspace))
        async with Client(server) as remote:
            result = await remote.call_tool(
                "list_artifacts",
                {
                    "job_id": job_id,
                    "binding": {
                        "workspace_id": workspace.binding()["workspace_id"],
                        "workspace_epoch": workspace.epoch,
                    },
                },
            )
            assert not result.is_error
            assert result.structured_content == {"result": []}

    asyncio.run(check_mcp_listing())


def test_private_provider_symlink_alias_is_not_public(client):
    workspace, context, tools = workspace_tools(client)
    directory = workspace.require() / "results/agent/private-run"
    directory.mkdir(parents=True)
    private = directory / PROVIDER_CONTEXT_NAME
    private.write_bytes(b"opaque-encrypted-provider-context")
    alias = directory / "innocent.json"
    try:
        alias.symlink_to(private)
    except OSError:
        pytest.skip("Windows symbolic-link capability unavailable")
    assert is_private_agent_path(alias)
    listing = tools["list_files"](context, "results/agent/private-run", 0)
    assert not listing.entries
    with pytest.raises(UserError):
        tools["read_file"](context, alias.relative_to(workspace.require()).as_posix(), 65536)
    with pytest.raises(UserError):
        register_file(workspace, "private-run", alias, "task_file")
