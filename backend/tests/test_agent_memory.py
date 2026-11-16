"""Long-term memory: Agent read/edit of global and project scope, triggers and Markdown mirrors."""

import json

import pytest
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import install_model, tool_results

from app.agent.memory import (
    MemoryCreate,
    MemorySettings,
    MemoryStore,
    MemoryUpdate,
    memory_guide,
    remember_cue,
)
from app.core import UserError


def call(name, args, identifier):
    from pydantic_ai.models.function import DeltaToolCall

    return {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=identifier)}


def run_agent(client, request_id, prompt):
    response = client.post("/api/v1/agent/runs", json={"request_id": request_id, "prompt": prompt})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed", run
    return run


def test_store_scopes_and_markdown_mirrors(tmp_path):
    store = MemoryStore(tmp_path)
    user = store.create(MemoryCreate(content="回答使用中文，先给结论", kind="preference", scope="user"),
                        "proj-a", {"actor": "agent"})
    local = store.create(MemoryCreate(content="A 项目坐标系 EPSG:32650", scope="workspace"),
                         "proj-a", {"actor": "agent"})
    # Global memory is visible everywhere; project memory only in its own project.
    assert {item.id for item in store.search(None, "proj-a")} == {user.id, local.id}
    assert {item.id for item in store.search(None, "proj-b")} == {user.id}
    with pytest.raises(UserError):
        store.update(local.id, MemoryUpdate(content="越权修改"), "proj-b")
    with pytest.raises(UserError):
        store.create(MemoryCreate(content="无项目", scope="workspace"), None, {})
    edited = store.update(user.id, MemoryUpdate(content="回答使用中文，先给结论再给证据", pinned=True),
                          "proj-b")
    assert edited.pinned and "再给证据" in edited.content

    mirror_user = (tmp_path / "memory" / "user.md").read_text(encoding="utf-8")
    mirror_local = (tmp_path / "memory" / "workspaces" / "proj-a.md").read_text(encoding="utf-8")
    assert "再给证据" in mirror_user and "[pinned]" in mirror_user and "EPSG" not in mirror_user
    assert "EPSG:32650" in mirror_local and "回答使用中文" not in mirror_local
    assert not (tmp_path / "memory" / "workspaces" / "proj-b.md").exists()

    store.update(local.id, MemoryUpdate(status="invalidated"), "proj-a", reason="坐标系已改")
    assert "EPSG" not in (tmp_path / "memory" / "workspaces" / "proj-a.md").read_text(encoding="utf-8")
    store.delete(user.id, "proj-a")
    assert user.content not in (tmp_path / "memory" / "user.md").read_text(encoding="utf-8")


def test_guide_and_remember_cue():
    assert remember_cue("以后回答都先给结论") and remember_cue("Please remember I use EPSG:4326")
    assert not remember_cue("当前一共有多少个小区")
    enabled = MemorySettings()
    plain = memory_guide(enabled, read_only=False, prompt="当前有多少小区")
    cued = memory_guide(enabled, read_only=False, prompt="记住：我们项目统一用 EPSG:32650")
    assert "scope=user" in plain and "remember/lasting-rule cue" not in plain
    assert "remember/lasting-rule cue" in cued
    assert "read-only" in memory_guide(enabled, read_only=True, prompt="记住这个")
    assert "read-only" in memory_guide(MemorySettings(agent_write=False), read_only=False, prompt="记住这个")
    assert memory_guide(MemorySettings(enabled=False), read_only=False, prompt="记住这个") == ""


def test_agent_reads_and_edits_global_and_project_memory(client, observation):
    configure(client)
    seen: dict = {}
    saved: dict = {}

    async def first(messages, _info):
        results = tool_results(messages)
        if not results:
            yield call("save_memory", {"content": "用户偏好：回答先给结论", "kind": "preference",
                                       "scope": "user", "pinned": True}, "save-user")
        elif len(results) == 1:
            saved["user"] = results[0].content
            yield call("save_memory", {"content": "本项目统一使用 EPSG:32650", "kind": "fact",
                                       "scope": "workspace"}, "save-project")
        else:
            saved["project"] = results[1].content
            yield "已记住"

    install_model(client, first, seen=seen)
    run_agent(client, "mem-1", "记住：回答先给结论；本项目统一使用 EPSG:32650")
    assert "remember/lasting-rule cue" in seen["instructions"][0]
    assert saved["user"]["scope"] == "user" and saved["project"]["scope"] == "workspace"
    listing = client.get("/api/v1/agent/memories").json()
    by_scope = {item["scope"]: item for item in listing}
    assert by_scope["user"]["source"]["actor"] == "agent" and by_scope["user"]["pinned"]
    assert by_scope["workspace"]["content"] == "本项目统一使用 EPSG:32650"

    store = client.app.state.agent_runtime.memory
    assert "回答先给结论" in (store.files / "user.md").read_text(encoding="utf-8")
    project_files = list((store.files / "workspaces").glob("*.md"))
    assert len(project_files) == 1 and "EPSG:32650" in project_files[0].read_text(encoding="utf-8")

    # A later run reads both scopes through search_memory and edits both through update_memory.
    found: dict = {}

    async def second(messages, _info):
        results = tool_results(messages)
        if not results:
            yield call("search_memory", {"query": "", "scope": "all"}, "search")
        elif len(results) == 1:
            found["items"] = results[0].content
            ids = {item["scope"]: item["id"] for item in results[0].content}
            yield call("update_memory", {"memory_id": ids["workspace"],
                                         "content": "本项目统一使用 EPSG:32651"}, "edit-project")
        elif len(results) == 2:
            ids = {item["scope"]: item["id"] for item in found["items"]}
            yield call("update_memory", {"memory_id": ids["user"],
                                         "content": "用户偏好：回答先给结论，再给证据"}, "edit-user")
        else:
            yield "已更新"

    install_model(client, second, seen=seen)
    run_agent(client, "mem-2", "把坐标系改成 32651，并补充回答习惯")
    assert {item["scope"] for item in found["items"]} == {"user", "workspace"}
    contents = {item["scope"]: item["content"] for item in client.get("/api/v1/agent/memories").json()}
    assert contents == {"user": "用户偏好：回答先给结论，再给证据", "workspace": "本项目统一使用 EPSG:32651"}
    assert "再给证据" in (store.files / "user.md").read_text(encoding="utf-8")
    assert "32651" in project_files[0].read_text(encoding="utf-8")


def test_agent_memory_write_disabled_and_home_scope(client, observation):
    configure(client)
    client.put("/api/v1/agent/memory/settings", json={"enabled": True, "auto_recall": True,
                                                      "agent_write": False})
    outcome: dict = {}

    async def refused(messages, _info):
        results = tool_results(messages)
        if not results:
            yield call("save_memory", {"content": "不应保存", "scope": "user"}, "blocked")
        else:
            outcome["result"] = str(results[0].content)
            yield "未保存"

    seen: dict = {}
    install_model(client, refused, seen=seen)
    run_agent(client, "mem-off", "记住这条")
    assert "read-only" in seen["instructions"][0]
    assert "disabled" in outcome["result"]
    assert client.get("/api/v1/agent/memories").json() == []

    # The home workspace (no open project) can save global memory that projects then see.
    client.put("/api/v1/agent/memory/settings", json={"enabled": True, "auto_recall": True,
                                                      "agent_write": True})
    project_path = client.get("/api/v1/workspace").json()["path"]
    assert client.post("/api/v1/workspace/close").status_code == 200

    async def home_script(messages, _info):
        if not tool_results(messages):
            yield call("save_memory", {"content": "用户偏好：输出使用国际单位", "kind": "preference",
                                       "scope": "user"}, "home-save")
        else:
            yield "已保存"

    install_model(client, home_script, seen=seen)
    home = client.app.state.home_runtime
    home.model_factory = client.app.state.agent_runtime.model_factory
    run_agent(client, "mem-home", "以后输出都使用国际单位")
    client.app.state.access.grant(project_path)
    assert client.post("/api/v1/workspace/open", json={"path": project_path}).status_code == 200
    visible = client.get("/api/v1/agent/memories").json()
    assert [item["content"] for item in visible] == ["用户偏好：输出使用国际单位"]


def test_agent_invalidates_then_restores_same_entry(client, observation):
    configure(client)
    created = client.post("/api/v1/agent/memories", json={
        "content": "主要处理水稻、小麦、玉米三类作物", "kind": "fact", "scope": "user"}).json()
    seen: dict = {}

    async def undo(messages, _info):
        results = tool_results(messages)
        if not results:
            yield call("invalidate_memory", {"memory_id": created["id"], "reason": "测试"}, "off")
        elif len(results) == 1:
            yield call("search_memory", {"query": "水稻", "include_invalidated": True}, "find")
        elif len(results) == 2:
            seen["found"] = results[1].content
            yield call("restore_memory", {"memory_id": results[1].content[0]["id"]}, "on")
        else:
            yield "已恢复"

    install_model(client, undo, seen=seen)
    run_agent(client, "mem-restore", "先停用再撤销")
    assert seen["found"][0]["status"] == "invalidated"
    items = client.get("/api/v1/agent/memories").json()
    assert [(item["id"], item["status"], item["invalidated_reason"]) for item in items] == [
        (created["id"], "active", None)]
    store = client.app.state.agent_runtime.memory
    assert "水稻" in (store.files / "user.md").read_text(encoding="utf-8")
