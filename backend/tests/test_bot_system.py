"""End-to-end tests for Personal Bot (Soul, Cross-Project Memory, Scheduler/Heartbeat,
Silent Cross-Project Delegation) and WeChat iLink Messaging Channel.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from test_agent_runtime import configure

from app.agent.bot_scheduler import (
    in_quiet_hours,
    is_heartbeat_ok,
    next_cron_occurrence,
    validate_cron,
)
from app.agent.channels.wechat_ilink import (
    TOKEN_STALE_WINDOW,
    aes_ecb_decrypt,
    aes_ecb_encrypt,
    format_wechat_markdown,
    parse_aes_key,
    validate_send_text,
)
from app.agent.openui import SurfaceView
from app.agent.openui_image import render_surface_to_png
from app.core import UserError


def _user_texts(messages) -> list[str]:
    # The request-scoped clock and appended instruction changes reach this model as `<system>` blocks.
    return [
        str(part.content)
        for msg in messages
        for part in msg.parts
        if isinstance(part, UserPromptPart) and not str(part.content).startswith("<system")
    ]


def _tool_returns(messages) -> list[ToolReturnPart]:
    return [part for msg in messages for part in msg.parts if isinstance(part, ToolReturnPart)]


def _install_runtime_model(runtime, script, title="助理会话", seen=None):
    def title_fn(messages, _info):
        if seen is not None:
            seen.setdefault("titles", []).append(_user_texts(messages))
        return ModelResponse(parts=[TextPart(title)])

    async def stream_fn(messages, info):
        if info.instructions and "Name this conversation" in info.instructions:
            yield title
            return
        if seen is not None:
            seen.setdefault("instructions", []).append(info.instructions or "")
            seen.setdefault("prompts", []).append(_user_texts(messages))
        async for chunk in script(messages, info):
            yield chunk

    runtime.model_factory = lambda _cfg: FunctionModel(function=title_fn, stream_function=stream_fn)


def _wait_scoped_run(client, run_id: str, scope: str = "home", timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    headers = {"X-Agent-Scope": scope} if scope else {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/v1/agent/runs/{run_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        if data["status"] in ("completed", "failed", "cancelled", "waiting_approval", "waiting_input", "paused"):
            return data
        time.sleep(0.05)
    raise AssertionError(f"Run {run_id} did not settle in time")


def _rendered_parts(messages) -> list[str]:
    rendered = []
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolCallPart):
                rendered.append(f"call:{part.tool_name}:{part.args_as_json_str()}")
            elif hasattr(part, "content"):
                rendered.append(f"{part.part_kind}:{part.content}")
    return rendered


def test_bot_turns_keep_cached_prompt_prefix(client, monkeypatch):
    configure(client)
    ticks = iter(range(100))
    monkeypatch.setattr("app.agent.runtime.clock_instruction", lambda: f"Current date and time: tick {next(ticks)}")
    requests: list[tuple[str, list[str]]] = []

    async def script(messages, info):
        requests.append((info.instructions or "", _rendered_parts(messages)))
        if len(requests) == 1:
            yield {0: DeltaToolCall(name="read_bot_soul", json_args="{}", tool_call_id="call-cache-soul")}
        else:
            yield "好的"

    _install_runtime_model(client.app.state.home_runtime, script)
    home = {"X-Agent-Scope": "home"}
    first = client.post("/api/v1/agent/runs", headers=home,
                        json={"request_id": "cache-turn-1", "prompt": "看看你的设定"})
    assert first.status_code == 202, first.text
    assert _wait_scoped_run(client, first.json()["id"])["status"] == "completed"
    assert client.put("/api/v1/bot/soul", json={"soul": "# SOUL\n你是注重缓存稳定的测试助理。\n"}).status_code == 200
    second = client.post("/api/v1/agent/runs", headers=home,
                         json={"request_id": "cache-turn-2", "prompt": "继续"})
    assert second.status_code == 202, second.text
    assert second.json()["conversation_id"] == first.json()["conversation_id"] == "bot-main"
    assert _wait_scoped_run(client, second.json()["id"])["status"] == "completed"

    assert len(requests) == 3
    prefixes = {instructions for instructions, _ in requests}
    assert len(prefixes) == 1, "every request and turn must share one byte-identical instruction prefix"
    prefix = prefixes.pop()
    assert "Current date and time" not in prefix and "注重缓存稳定" not in prefix
    for index, (_, parts) in enumerate(requests):
        clocks = [part for part in parts if "Current date and time: tick" in part]
        assert len(clocks) == 1 and f"tick {index}" in clocks[0]
    previous = [part for part in requests[1][1] if "Current date and time: tick" not in part]
    assert requests[2][1][:len(previous)] == previous, "the next turn must extend the cached conversation"
    assert any("注重缓存稳定" in part and "agent:bindings" in part for part in requests[2][1][len(previous):])


@pytest.mark.parametrize(("limit", "expected_count"), [(1, 1), (12, 2), (20, 2)])
def test_bot_recent_projects_accepts_model_limit(client, tmp_path, limit, expected_count):
    configure(client)
    runtime = client.app.state.home_runtime
    project_path = client.get("/api/v1/workspace").json()["path"]
    older_path = str(tmp_path / "离线项目")
    runtime.settings.write({"recent": [project_path, older_path]})
    seen = []

    async def script(messages, info):
        returns = _tool_returns(messages)
        if not returns:
            schema = next(tool.parameters_json_schema for tool in info.function_tools
                          if tool.name == "list_recent_projects")
            assert schema["properties"]["limit"]["type"] == "integer"
            yield {0: DeltaToolCall(name="list_recent_projects", json_args=json.dumps({"limit": limit}),
                                    tool_call_id="list-recent")}
        else:
            seen.append(returns[-1])
            yield "已列出最近使用的项目"

    _install_runtime_model(runtime, script)
    response = client.post("/api/v1/agent/runs", headers={"X-Agent-Scope": "home"},
                           json={"request_id": "bot-recent", "prompt": "列出最近使用的项目"})
    assert response.status_code == 202 and response.json()["conversation_id"] == "bot-main", response.text
    run = _wait_scoped_run(client, response.json()["id"])
    assert run["status"] == "completed", run
    assert run["usage"]["tool_calls"] == 1
    assert len(seen) == 1 and seen[0].outcome == "success"
    assert [item["path"] for item in seen[0].content] == [project_path, older_path][:expected_count]
    assert seen[0].content[0]["name"] == "测试项目"


def test_bot_soul_and_config_lifecycle(client):
    configure(client)
    ov = client.get("/api/v1/bot/overview")
    assert ov.status_code == 200, ov.text
    overview = ov.json()
    assert overview["conversation_id"] == "bot-main"
    assert overview["config"]["bot_name"] == "小穗"

    soul_resp = client.get("/api/v1/bot/soul")
    assert soul_resp.status_code == 200
    soul = soul_resp.json()
    assert "SOUL" in soul["soul"]
    assert "HEARTBEAT" in soul["heartbeat"]
    assert Path(soul["soul_path"]).is_file()
    assert Path(soul["heartbeat_path"]).is_file()

    # Update via REST API and verify revision backup is written.
    updated = client.put(
        "/api/v1/bot/soul",
        json={
            "soul": "# SOUL\n你是严谨的小麦表型管家，偏好直接列出小区极值。\n",
            "config": {"bot_name": "麦田管家", "close_to_tray": False, "notify_desktop_tasks": "all"},
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["config"]["bot_name"] == "麦田管家"
    assert updated.json()["config"]["close_to_tray"] is False
    revisions_dir = Path(soul["soul_path"]).parent / "revisions"
    assert any(revisions_dir.glob("SOUL-*.md"))

    # Verify Bot runtime receives SOUL.md in system instructions and can call update_bot_soul.
    seen: dict = {}

    async def bot_script(messages, _info):
        if not _tool_returns(messages):
            yield {
                0: DeltaToolCall(
                    name="update_bot_soul",
                    json_args=json.dumps({
                        "soul": "# SOUL\n你是小麦抗倒伏首席助理。\n",
                        "reason": "user_preference",
                    }),
                    tool_call_id="call-soul-1",
                )
            }
        else:
            yield "已更新个人助理准则。"

    _install_runtime_model(client.app.state.home_runtime, bot_script, seen=seen)
    run_resp = client.post(
        "/api/v1/agent/runs",
        headers={"X-Agent-Scope": "home"},
        json={"request_id": "bot-soul-turn-1", "prompt": "把你的身份改为小麦抗倒伏首席助理"},
    )
    assert run_resp.status_code == 202, run_resp.text
    created = run_resp.json()
    assert created["conversation_id"] == "bot-main"
    settled = _wait_scoped_run(client, created["id"], scope="home")
    assert settled["status"] == "completed"
    assert "你是严谨的小麦表型管家" in seen["instructions"][0]

    latest_soul = client.get("/api/v1/bot/soul").json()
    assert "小麦抗倒伏首席助理" in latest_soul["soul"]

    reset = client.post("/api/v1/bot/soul:reset", json={"target": "both"})
    assert reset.status_code == 200
    assert "HEARTBEAT_OK" in reset.json()["heartbeat"]


def test_bot_cross_project_memory_and_mirror(client, tmp_path):
    configure(client)
    first_project_path = client.get("/api/v1/workspace").json()["path"]

    # Create a memory in Project A.
    m1 = client.post(
        "/api/v1/agent/memories",
        json={
            "content": "如皋试验田 RGT01 拔节期优先看 GNDVI 与株高 P95",
            "kind": "preference",
            "scope": "workspace",
            "experiment_name": "RGT01",
            "tags": ["如皋", "拔节期"],
            "pinned": True,
        },
    )
    assert m1.status_code == 201, m1.text
    assert m1.json()["workspace_name"] == "测试项目"
    assert m1.json()["experiment_name"] == "RGT01"

    # Create Project B, add a workspace memory there, then switch back to Project A.
    second_path = str(tmp_path / "盐城第二项目")
    client.app.state.access.grant(second_path)
    r_create = client.post(
        "/api/v1/workspace/create",
        json={"path": second_path, "name": "盐城晚播站", "code": "YCWB", "region_code": "320902"},
    )
    assert r_create.status_code == 200, r_create.text
    m2 = client.post(
        "/api/v1/agent/memories",
        json={
            "content": "盐城晚播站无人机航高统一为 30m，边缘缓冲 0.25m",
            "kind": "fact",
            "scope": "workspace",
            "experiment_name": "YC2026",
            "tags": ["盐城", "航高"],
            "pinned": False,
        },
    )
    assert m2.status_code == 201, m2.text

    # Reopen Project A in foreground.
    reopen = client.post("/api/v1/workspace/open", json={"path": first_project_path})
    assert reopen.status_code == 200

    # Normal project memory list only sees Project A + user scope; all_workspaces=true sees both!
    scoped_list = client.get("/api/v1/agent/memories", params={"scope": "all"}).json()
    assert any("如皋试验田" in item["content"] for item in scoped_list)
    assert not any("盐城晚播站" in item["content"] for item in scoped_list)

    cross_list = client.get(
        "/api/v1/agent/memories",
        params={"scope": "all", "all_workspaces": True},
    ).json()
    assert any(item["workspace_name"] == "测试项目" and item["experiment_name"] == "RGT01" for item in cross_list)
    assert any(item["workspace_name"] == "盐城晚播站" and item["experiment_name"] == "YC2026" for item in cross_list)

    # Verify `<YZPT_CONFIG>/bot/MEMORY.md` mirror was written.
    mirror_path = client.app.state.bot_service.settings.directory / "bot" / "MEMORY.md"
    assert mirror_path.is_file()
    mirror_text = mirror_path.read_text(encoding="utf-8")
    assert "如皋试验田" in mirror_text
    assert "盐城晚播站" in mirror_text

    # Verify Bot runtime tool `search_memory` searches across ALL projects!
    tool_outputs: list[str] = []

    async def bot_mem_script(messages, _info):
        returns = _tool_returns(messages)
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="search_memory",
                    json_args=json.dumps({"query": "盐城 航高", "scope": "all"}),
                    tool_call_id="call-mem-search",
                )
            }
        else:
            tool_outputs.append(str(returns[-1].content))
            yield "查到了盐城晚播站 30m 航高配置。"

    _install_runtime_model(client.app.state.home_runtime, bot_mem_script)
    r_turn = client.post(
        "/api/v1/agent/runs",
        headers={"X-Agent-Scope": "home"},
        json={"request_id": "bot-mem-1", "prompt": "帮我查一下盐城项目的航高记忆"},
    )
    settled = _wait_scoped_run(client, r_turn.json()["id"], scope="home")
    assert settled["status"] == "completed"
    assert any("盐城晚播站" in out for out in tool_outputs)


def test_bot_cron_scheduler_and_heartbeat_suppression(client):
    configure(client)

    # 1. Pure-Python Cron & Quiet-Hours unit checks
    validate_cron("0 9 * * 1-5")
    validate_cron("*/15 8-18 * * 0,7")
    with pytest.raises(UserError):
        validate_cron("bad cron")
    ref = datetime(2026, 11, 30, 8, 45, tzinfo=timezone.utc).astimezone()
    nxt = next_cron_occurrence("0 * * * *", after=ref)
    assert nxt > ref and nxt.minute == 0
    assert in_quiet_hours("23:00", "08:00", datetime(2026, 11, 30, 23, 30))
    assert in_quiet_hours("23:00", "08:00", datetime(2026, 11, 30, 6, 15))
    assert not in_quiet_hours("23:00", "08:00", datetime(2026, 11, 30, 14, 0))
    assert is_heartbeat_ok("HEARTBEAT_OK")
    assert is_heartbeat_ok("`HEARTBEAT_OK`\n")
    assert not is_heartbeat_ok("发现盐城项目质控异常，请复核。")

    # 2. Heartbeat silent suppression (`HEARTBEAT_OK` must NOT clutter `bot-main` or notifications)
    heartbeat_mode = {"alert": False}

    async def hb_script(_messages, _info):
        if heartbeat_mode["alert"]:
            yield "巡检提醒：如皋试验田第 2 期株高待人工复核。"
        else:
            yield "HEARTBEAT_OK"

    _install_runtime_model(client.app.state.home_runtime, hb_script)

    hb1 = client.post("/api/v1/bot/heartbeat:run")
    assert hb1.status_code == 200, hb1.text
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        ov = client.get("/api/v1/bot/overview").json()
        if ov["heartbeat"]["last_status"] == "silent":
            break
        time.sleep(0.05)
    assert client.get("/api/v1/bot/overview").json()["heartbeat"]["last_status"] == "silent"
    assert client.get("/api/v1/bot/overview").json()["unread_count"] == 0
    # Internal heartbeat session is hidden from user-visible home sessions & runs!
    home_sessions = client.get("/api/v1/agent/sessions", headers={"X-Agent-Scope": "home"}).json()
    assert all(s["id"] != "bot-heartbeat-internal" for s in home_sessions)

    # 3. Actionable Heartbeat surfaces into `bot-main` and increments unread notifications
    heartbeat_mode["alert"] = True
    hb2 = client.post("/api/v1/bot/heartbeat:run")
    assert hb2.status_code == 200
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        ov = client.get("/api/v1/bot/overview").json()
        if ov["heartbeat"]["last_status"] == "notified" and ov["unread_count"] >= 1:
            break
        time.sleep(0.05)
    ov = client.get("/api/v1/bot/overview").json()
    assert ov["heartbeat"]["last_status"] == "notified"
    assert ov["unread_count"] >= 1
    notes = client.get("/api/v1/bot/notifications").json()
    assert any("株高待人工复核" in n["preview"] for n in notes)

    # Mark notifications read
    read_resp = client.post("/api/v1/bot/notifications:read", json={"notification_ids": None})
    assert read_resp.status_code == 200
    assert client.get("/api/v1/bot/overview").json()["unread_count"] == 0

    # 4. Schedule CRUD + manual run (`:run`)
    async def sched_script(_messages, _info):
        yield "今日早报：2 个试验项目运行正常，无失败作业。"

    _install_runtime_model(client.app.state.home_runtime, sched_script)
    created_sched = client.post(
        "/api/v1/bot/schedules",
        json={
            "title": "每日早报",
            "prompt": "汇总各项目昨日状态",
            "kind": "cron",
            "cron_expr": "30 8 * * 1-5",
            "enabled": True,
            "push_wechat": False,
        },
    )
    assert created_sched.status_code == 201, created_sched.text
    sched_id = created_sched.json()["id"]

    triggered = client.post(f"/api/v1/bot/schedules/{sched_id}:run")
    assert triggered.status_code == 200
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        scheds = client.get("/api/v1/bot/schedules").json()
        target = next(s for s in scheds if s["id"] == sched_id)
        if target["run_count"] >= 1 and target["last_status"] == "succeeded":
            break
        time.sleep(0.05)
    scheds = client.get("/api/v1/bot/schedules").json()
    assert next(s for s in scheds if s["id"] == sched_id)["last_status"] == "succeeded"
    assert client.delete(f"/api/v1/bot/schedules/{sched_id}").status_code == 200


def test_bot_cross_project_inspection_and_silent_background_delegation(client, tmp_path):
    configure(client)
    foreground_path = client.get("/api/v1/workspace").json()["path"]

    # Create a second breeding project, then switch desktop back to Project A so Project B is closed!
    bg_path = str(tmp_path / "南通背景项目")
    client.app.state.access.grant(bg_path)
    assert client.post(
        "/api/v1/workspace/create",
        json={"path": bg_path, "name": "南通抗病筛选", "code": "NTKB", "region_code": "320682"},
    ).status_code == 200
    assert client.post("/api/v1/workspace/open", json={"path": foreground_path}).status_code == 200
    assert client.get("/api/v1/workspace").json()["project"]["name"] == "测试项目"

    # Patch background-mounted project runtime model via BotDelegationManager._mount_background_project
    original_mount = client.app.state.bot_service.delegations._mount_background_project

    async def bg_project_script(messages, _info):
        returns = _tool_returns(messages)
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="load_capability",
                    json_args=json.dumps({"id": "data_import"}),
                    tool_call_id="bg-load-import",
                )
            }
        elif len(returns) == 1:
            yield {
                0: DeltaToolCall(
                    name="ensure_import_experiment",
                    json_args=json.dumps({"code": "NT26A", "name": "南通赤霉病春播试验"}),
                    tool_call_id="bg-create-exp",
                )
            }
        else:
            yield "已在南通抗病筛选项目中创建实验 NT26A（南通赤霉病春播试验）。"

    def patched_mount(target_path: Path):
        runtime = original_mount(target_path)
        _install_runtime_model(runtime, bg_project_script, title="南通实验创建")
        return runtime

    client.app.state.bot_service.delegations._mount_background_project = patched_mount

    callback_prompts: list[str] = []

    async def bot_coord_script(messages, _info):
        user_prompts = _user_texts(messages)
        last_prompt = user_prompts[-1] if user_prompts else ""
        if "[委派任务回调" in last_prompt:
            callback_prompts.append(last_prompt)
            yield "收到回调：南通抗病筛选项目的实验 NT26A 已创建完成。"
            return
        returns = _tool_returns(messages)
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="list_known_projects",
                    json_args="{}",
                    tool_call_id="call-list-proj",
                )
            }
        elif len(returns) == 1:
            yield {
                0: DeltaToolCall(
                    name="delegate_project_task",
                    json_args=json.dumps({
                        "project": "南通抗病筛选",
                        "goal": "创建实验 NT26A 南通赤霉病春播试验",
                        "push_wechat": False,
                    }),
                    tool_call_id="call-del-proj",
                )
            }
        else:
            yield "已向「南通抗病筛选」项目后台委派创建实验任务，完成后向你汇报。"

    _install_runtime_model(client.app.state.home_runtime, bot_coord_script)

    r_bot = client.post(
        "/api/v1/agent/runs",
        headers={"X-Agent-Scope": "home"},
        json={"request_id": "bot-del-1", "prompt": "帮我在南通抗病筛选项目里新建实验 NT26A"},
    )
    assert r_bot.status_code == 202, r_bot.text
    settled_bot = _wait_scoped_run(client, r_bot.json()["id"], scope="home")
    assert settled_bot["status"] == "completed"
    # Verify `delegate_project_task` automatically published the live `BotDelegations` OpenUI surface!
    ui_surfaces = settled_bot.get("ui_surfaces") or {}
    assert any("BotDelegations(" in s.get("program", "") for s in ui_surfaces.values()), ui_surfaces

    # Wait for background delegation to complete AND trigger the callback turn on `bot-main`!
    deadline = time.monotonic() + 20.0
    completed_del = None
    while time.monotonic() < deadline:
        dels = client.get("/api/v1/bot/delegations").json()
        if dels and dels[0]["status"] == "completed" and callback_prompts:
            completed_del = dels[0]
            break
        time.sleep(0.08)

    assert completed_del is not None, client.get("/api/v1/bot/delegations").json()
    assert completed_del["project_name"] == "南通抗病筛选"
    assert completed_del["title"] == "南通实验创建"
    assert completed_del["started_at"]
    assert completed_del["finished_at"]
    assert "NT26A" in (completed_del["summary"] or "")
    assert callback_prompts, "Expected automatic completion callback turn on bot-main"

    # Foreground desktop project NEVER switched away from Project A!
    assert client.get("/api/v1/workspace").json()["project"]["name"] == "测试项目"

    # Cross-project inspection & conversation reader see the newly created experiment & transcript!
    overview = client.app.state.bot_service.delegations.inspect_project_overview("南通抗病筛选")
    assert any(exp["code"] == "NT26A" for exp in overview["experiments"])
    transcript = client.app.state.bot_service.delegations.read_task_conversation(
        completed_del["conversation_id"], project="南通抗病筛选",
    )
    assert transcript["turns"]
    assert "NT26A" in transcript["turns"][-1]["answer"]

    # Opening Project B in foreground cleanly releases the background mounted runtime!
    assert len(client.app.state.bot_service.delegations.mounted) == 1
    open_bg = client.post("/api/v1/workspace/open", json={"path": bg_path})
    assert open_bg.status_code == 200
    assert len(client.app.state.bot_service.delegations.mounted) == 0


def test_wechat_ilink_qr_bind_security_burst_media_and_proactive_push(client, tmp_path):
    configure(client)
    wechat = client.app.state.bot_service.wechat
    # Speed up burst idle window for fast deterministic test execution
    client.patch("/api/v1/bot/channels/wechat", json={"enabled": True, "burst_idle_seconds": 0.5})

    # 1. Crypto & text validation unit checks
    key_16 = b"0123456789abcdef"
    raw_payload = "小麦表型报告 PDF 内容 2026".encode("utf-8")
    encrypted = aes_ecb_encrypt(raw_payload, key_16)
    assert encrypted != raw_payload and len(encrypted) % 16 == 0
    assert aes_ecb_decrypt(encrypted, key_16) == raw_payload
    assert parse_aes_key(base64.b64encode(key_16).decode("ascii")) == key_16
    assert parse_aes_key(base64.b64encode(key_16.hex().encode("ascii")).decode("ascii")) == key_16
    assert validate_send_text("--delete-all") == "SEND_TEXT_LOOKS_LIKE_FLAG"
    assert validate_send_text("   ") == "SEND_TEXT_EMPTY"
    assert validate_send_text("正常汇报") is None
    adapted = format_wechat_markdown("- [x] 已核查\n- [ ] 待复测\n![概览图](file:///a.png)")
    assert "☑ 已核查" in adapted and "☐ 待复测" in adapted and "[图片：概览图]" in adapted

    # 2. Local CDN HTTP server for AES-128-ECB media upload verification
    uploaded_blobs: list[bytes] = []

    class CdnHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            uploaded_blobs.append(self.rfile.read(length))
            self.send_response(200)
            self.send_header("x-encrypted-param", "cdn-dl-param-001")
            self.end_headers()

        def log_message(self, *_args):
            pass

    cdn_server = HTTPServer(("127.0.0.1", 0), CdnHandler)
    cdn_port = cdn_server.server_address[1]
    cdn_thread = threading.Thread(target=cdn_server.serve_forever, daemon=True)
    cdn_thread.start()

    # 3. Mock WeChat iLink transport
    qr_state = {"polls": 0}
    inbound_queue: list[dict] = []
    sent_messages: list[dict] = []
    typing_calls: list[dict] = []
    fail_with_ctx_once = {"armed": False}

    def mock_ilink_transport(method: str, path: str, body: dict | None, *, token: str | None = None, timeout: float = 40.0):
        if "get_bot_qrcode" in path:
            return {"qrcode": "qr-ticket-123", "qrcode_img_content": "https://ilinkai.weixin.qq.com/qr/123"}
        if "get_qrcode_status" in path:
            qr_state["polls"] += 1
            if qr_state["polls"] == 1:
                return {"status": "scaned"}
            return {
                "status": "confirmed",
                "bot_token": "secret-ilink-bot-token-xyz",
                "ilink_bot_id": "wx_bot_001",
                "baseurl": "https://ilinkai.weixin.qq.com",
            }
        if path.endswith("getupdates"):
            if inbound_queue:
                batch = list(inbound_queue)
                inbound_queue.clear()
                return {"ret": 0, "msgs": batch, "get_updates_buf": "cursor-next-1"}
            time.sleep(0.08)
            return {"ret": 0, "msgs": [], "get_updates_buf": body.get("get_updates_buf", "") if body else ""}
        if path.endswith("getconfig"):
            return {"ret": 0, "typing_ticket": "ticket-typing-99"}
        if path.endswith("sendtyping"):
            typing_calls.append(body or {})
            return {"ret": 0}
        if path.endswith("getuploadurl"):
            return {"ret": 0, "upload_full_url": f"http://127.0.0.1:{cdn_port}/upload"}
        if path.endswith("sendmessage"):
            msg = (body or {}).get("msg") or {}
            if fail_with_ctx_once["armed"] and msg.get("context_token"):
                fail_with_ctx_once["armed"] = False
                return {"code": 0, "ret": -2, "errmsg": "context_token expired"}
            sent_messages.append(body or {})
            return {"code": 0, "ret": 0, "message_id": f"srv-msg-{len(sent_messages)}"}
        return {"ret": 0}

    wechat._http_transport = mock_ilink_transport

    try:
        # Step A: QR Login + SVG generation + credential secrecy
        qr_start = client.post("/api/v1/bot/channels/wechat/qr")
        assert qr_start.status_code == 200, qr_start.text
        qr_data = qr_start.json()
        assert qr_data["qrcode"] == "qr-ticket-123"
        assert qr_data["qrcode_image_data_url"].startswith("data:image/svg+xml;base64,")

        poll1 = client.get("/api/v1/bot/channels/wechat/qr/qr-ticket-123").json()
        assert poll1["status"] == "scaned"
        poll2 = client.get("/api/v1/bot/channels/wechat/qr/qr-ticket-123").json()
        assert poll2["status"] == "confirmed"
        assert poll2["authenticated"] is True
        assert poll2["bind_window_open"] is True

        # Ensure bot_token NEVER leaks in status or overview responses!
        raw_status_json = client.get("/api/v1/bot/channels/wechat").text
        assert "secret-ilink-bot-token-xyz" not in raw_status_json
        assert "secret-ilink-bot-token-xyz" not in client.get("/api/v1/bot/overview").text

        # Step B: First message inside bind window claims Ownership & sends welcome message
        inbound_queue.append({
            "message_id": "wx-bind-msg-1",
            "msg_type": 1,
            "from_user_id": "owner_alice@im.wechat",
            "context_token": "ctx-alice-1",
            "item_list": [{"type": 1, "text_item": {"text": "你好"}}],
        })
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            st = client.get("/api/v1/bot/channels/wechat").json()
            if st["owner_id"] == "owner_alice@im.wechat" and sent_messages:
                break
            time.sleep(0.05)

        st = client.get("/api/v1/bot/channels/wechat").json()
        assert st["owner_id"] == "owner_alice@im.wechat"
        assert st["bind_window_open"] is False
        assert any("已成功绑定表型解析个人助理" in json.dumps(m, ensure_ascii=False) for m in sent_messages)
        sent_messages.clear()

        # Step C: Unknown stranger is rejected by default & logged in `unknown_senders`
        inbound_queue.append({
            "message_id": "wx-stranger-1",
            "msg_type": 1,
            "from_user_id": "stranger_bob@im.wechat",
            "context_token": "ctx-bob-1",
            "item_list": [{"type": 1, "text_item": {"text": "试图越权指令"}}],
        })
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            st = client.get("/api/v1/bot/channels/wechat").json()
            if any(u["sender_id"] == "stranger_bob@im.wechat" for u in st["unknown_senders"]):
                break
            time.sleep(0.05)
        assert not sent_messages, "Stranger message must never trigger a Bot reply"

        # Desktop-only approval promotes sender
        approved = client.post(
            "/api/v1/bot/channels/wechat/senders:approve",
            json={"sender_id": "stranger_bob@im.wechat"},
        )
        assert approved.status_code == 200
        assert "stranger_bob@im.wechat" in approved.json()["owner_ids"]
        removed = client.post(
            "/api/v1/bot/channels/wechat/owners:remove",
            json={"sender_id": "stranger_bob@im.wechat"},
        )
        assert "stranger_bob@im.wechat" not in removed.json()["owner_ids"]

        # Step D: Rapid burst coalescing + quote resolution + typing indicator + Bot reply + dedupe
        wechat._upsert_quote_cache(
            {"prev-bot-msg-1": {"text": "上期如皋株高均值为 78.4 cm", "kind": "text", "from": "bot", "at": int(time.time())}},
        )
        bot_seen_prompts: list[str] = []

        async def wechat_bot_script(messages, _info):
            bot_seen_prompts.append(_user_texts(messages)[-1])
            yield "**收到！** 如皋试验田已安排复查。"

        _install_runtime_model(client.app.state.home_runtime, wechat_bot_script)

        # Push two rapid messages + a duplicate of message 1
        inbound_queue.extend([
            {
                "message_id": "wx-burst-1",
                "msg_type": 1,
                "from_user_id": "owner_alice@im.wechat",
                "context_token": "ctx-alice-2",
                "item_list": [{"type": 1, "text_item": {"text": "帮我看看"}}],
            },
            {
                "message_id": "wx-burst-1",  # duplicate! must be deduped via seen_ids
                "msg_type": 1,
                "from_user_id": "owner_alice@im.wechat",
                "context_token": "ctx-alice-2",
                "item_list": [{"type": 1, "text_item": {"text": "帮我看看"}}],
            },
            {
                "message_id": "wx-burst-2",
                "msg_type": 1,
                "from_user_id": "owner_alice@im.wechat",
                "context_token": "ctx-alice-3",
                "item_list": [{
                    "type": 1,
                    "text_item": {"text": "这一期的异常小区"},
                    "ref_msg": {"msg_id": "prev-bot-msg-1", "title": "旧摘要"},
                }],
            },
        ])

        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            if sent_messages and any(c.get("status") == 2 for c in typing_calls):
                break
            time.sleep(0.08)

        assert len(bot_seen_prompts) == 1, f"Expected coalesced single turn, got {bot_seen_prompts}"
        coalesced = bot_seen_prompts[0]
        assert "帮我看看" in coalesced and "这一期的异常小区" in coalesced
        assert "上期如皋株高均值为 78.4 cm" in coalesced  # resolved from quote_cache!
        assert any(c.get("status") == 1 for c in typing_calls)
        assert any(c.get("status") == 2 for c in typing_calls)
        reply_payload = sent_messages[-1]["msg"]
        assert reply_payload["context_token"] == "ctx-alice-3"
        reply_text = reply_payload["item_list"][0]["text_item"]["text"]
        assert "如皋试验田已安排复查" in reply_text

        # Step D2: OpenUI surface -> PNG image delivery for WeChat channel ONLY
        sent_messages.clear()
        uploaded_blobs.clear()

        async def wechat_openui_script(messages, _info):
            current_has_tool_return = any(isinstance(p, ToolReturnPart) for p in messages[-1].parts)
            if not current_has_tool_return:
                yield {
                    0: DeltaToolCall(
                        name="show_result_table",
                        json_args=json.dumps({
                            "title": "2025邓州玉米试验观测期次",
                            "columns": ["序号", "观测日期", "数据集数", "数字小区数"],
                            "rows": [
                                {"cells": [1, "2025-06-27", 4, 66]},
                                {"cells": [2, "2025-07-03", 4, 66]},
                                {"cells": [3, "2025-07-14", 4, 66]},
                            ],
                        }, ensure_ascii=False),
                        tool_call_id=f"call-wx-openui-{len(messages)}",
                    )
                }
            else:
                yield "2025邓州玉米试验共 8 期观测（详见上方表格）。"

        _install_runtime_model(client.app.state.home_runtime, wechat_openui_script)

        # Desktop turn first: must keep live OpenUI surface on the run WITHOUT sending anything to WeChat!
        desk_turn = client.post(
            "/api/v1/agent/runs",
            headers={"X-Agent-Scope": "home"},
            json={"request_id": "desk-openui-only-1", "prompt": "桌面端查看邓州玉米试验观测期次"},
        )
        assert desk_turn.status_code == 202, desk_turn.text
        desk_settled = _wait_scoped_run(client, desk_turn.json()["id"], scope="home")
        assert desk_settled["status"] == "completed"
        assert "result-table" in (desk_settled.get("ui_surfaces") or {})
        assert not sent_messages, "Desktop turn must never trigger WeChat image/text delivery"
        assert not uploaded_blobs

        # Now send from WeChat: must upload PNG image FIRST (`type == 2`), THEN send text (`type == 1`)!
        inbound_queue.append({
            "message_id": "wx-openui-q1",
            "msg_type": 1,
            "from_user_id": "owner_alice@im.wechat",
            "context_token": "ctx-alice-openui",
            "item_list": [{"type": 1, "text_item": {"text": "2025邓州玉米实验有哪几期观测"}}],
        })
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            if len(sent_messages) >= 2:
                break
            time.sleep(0.08)

        assert len(sent_messages) == 2, f"Expected [image_item, text_item], got {sent_messages}"
        first_item = sent_messages[0]["msg"]["item_list"][0]
        second_item = sent_messages[1]["msg"]["item_list"][0]
        assert first_item["type"] == 2, f"Expected OpenUI PNG image first, got {first_item}"
        assert second_item["type"] == 1
        assert "详见上方表格" in second_item["text_item"]["text"]
        assert len(uploaded_blobs) == 1
        ui_aes_key = parse_aes_key(first_item["image_item"]["aeskey"] if "aeskey" in first_item["image_item"] else first_item["image_item"]["media"]["aes_key"])
        decrypted_png = aes_ecb_decrypt(uploaded_blobs[0], ui_aes_key)
        assert decrypted_png.startswith(b"\x89PNG\r\n\x1a\n")
        uploaded_blobs.clear()

        # Step E: Proactive push, tokenless retry, send_ledger idempotency & encrypted file upload
        sent_messages.clear()
        # Verify REST `/channels/wechat:test` proactive send works
        test_push = client.post("/api/v1/bot/channels/wechat:test", json={"text": "主动推送连通性核验"})
        assert test_push.status_code == 200, test_push.text
        assert len(sent_messages) == 1

        # Verify proactive send with stale context_token automatically retries without context_token!
        sent_messages.clear()
        fail_with_ctx_once["armed"] = True
        retry_ok = wechat._send_item_sync(
            "owner_alice@im.wechat",
            "ctx-stale-999",
            {"type": 1, "text_item": {"text": "陈旧令牌回退重试"}},
            proactive=True,
            idempotency_key="idem-tokenless-retry",
        )
        assert retry_ok is True
        assert len(sent_messages) == 1
        assert "context_token" not in sent_messages[0]["msg"]  # succeeded via tokenless fallback!

        # Idempotent ledger check: same idempotency_key will not re-send!
        sent_messages.clear()
        ok1 = wechat._send_item_sync(
            "owner_alice@im.wechat",
            "ctx-alice-3",
            {"type": 1, "text_item": {"text": "幂等消息"}},
            proactive=True,
            idempotency_key="idem-test-001",
        )
        ok2 = wechat._send_item_sync(
            "owner_alice@im.wechat",
            "ctx-alice-3",
            {"type": 1, "text_item": {"text": "幂等消息"}},
            proactive=True,
            idempotency_key="idem-test-001",
        )
        assert ok1 is True and ok2 is True
        assert len(sent_messages) == 1

        # Encrypted file delivery via CDN
        sample_doc = tmp_path / "鉴选简报.pdf"
        sample_bytes = b"%PDF-1.4 mock report bytes for AES-128-ECB CDN check"
        sample_doc.write_bytes(sample_bytes)
        uploaded_info = wechat._upload_media_sync(
            "owner_alice@im.wechat", sample_bytes, 4, "secret-ilink-bot-token-xyz",
        )
        file_item = wechat._build_media_item(sample_doc, uploaded_info, 4)
        file_ok = wechat._send_item_sync(
            "owner_alice@im.wechat",
            "ctx-alice-3",
            file_item,
            proactive=True,
            idempotency_key="idem-file-001",
        )
        assert file_ok is True
        assert len(uploaded_blobs) == 1
        file_msg = sent_messages[-1]["msg"]["item_list"][0]
        assert file_msg["type"] == 4
        assert file_msg["file_item"]["file_name"] == "鉴选简报.pdf"
        aes_key_used = parse_aes_key(file_msg["file_item"]["media"]["aes_key"])
        assert aes_ecb_decrypt(uploaded_blobs[0], aes_key_used) == sample_bytes

        # Step F: `-14` stale window vs true expiry
        assert wechat._note_token_stale() is False
        assert wechat.status().token_stale is True
        wechat.stale_file.write_text(
            json.dumps({"first_seen": int(time.time()) - TOKEN_STALE_WINDOW - 10}),
            encoding="utf-8",
        )
        assert wechat._note_token_stale() is True
        assert wechat.status().token_expired is True
    finally:
        cdn_server.shutdown()


def test_openui_surface_to_png_renderer(tmp_path):
    from PIL import Image

    rich_program = "\n".join([
        'root = Stack([head, cap, kpis, tabs, follow])',
        'head = Text("2025邓州玉米试验观测总览", "heading")',
        'cap = Text("共 8 期无人机正射与 DSM 观测，跨期株高请勿直接混比", "caption")',
        'kpis = Stack([m1, m2, m3], "row")',
        'm1 = Metric("观测期数", 8, "期", "success")',
        'm2 = Metric("每期小区", 66, "个")',
        'm3 = Metric("高程波动", "96–120", "m", "warning")',
        'tabs = Tabs([tab1, tab2])',
        'tab1 = Tab("期次明细", [tbl])',
        'tbl = Table([Col("期次"), Col("观测日期"), Col("数据集数"), Col("备注")], [["R02", "2025-06-27", 4, "苗期基线"], ["R01", "2025-07-31", 3, null]], "按观测日期升序核对")',
        'tab2 = Tab("覆盖度对比", [bars, note])',
        'bars = BarChart(["06-27", "07-14", "07-31"], [32.5, 68.2, 84.0], "%", "平均冠层覆盖度")',
        'note = Card([Badge("质控提醒", "warning"), Text("- **R01** 为末期导入批次\\n- 建议按日期引用")], "核验说明")',
        'follow = Button("导出 Excel", @ToAssistant("导出 8 期汇总表"), "primary")',
    ])
    surface = SurfaceView(
        surface_id="ui-dengzhou",
        run_id="run-wx-1",
        conversation_id="bot-main",
        title="邓州玉米试验 · 8 期观测",
        program=rich_program,
        actions=["导出 8 期汇总表"],
        version=1,
        updated_at="2026-11-30T10:40:00+08:00",
    )
    png_path = render_surface_to_png(surface, out_dir=tmp_path)
    assert png_path is not None and png_path.is_file()
    with Image.open(png_path) as img:
        assert img.format == "PNG"
        assert img.width == 1360
        assert img.height > 400
        # Ensure non-blank rendering (multiple distinct colors present)
        colors = img.getcolors(maxcolors=256)
        assert colors is None or len(colors) > 8

    # Pure desktop Classic navigation surface must be skipped (returns None)
    nav_surface = SurfaceView(
        surface_id="classic-nav",
        run_id="run-wx-1",
        conversation_id="bot-main",
        title=None,
        program='root = Stack([l1])\nl1 = ClassicLink("map", "ws-demo", "查看地图")',
        version=1,
        updated_at="2026-11-30T10:40:00+08:00",
    )
    assert render_surface_to_png(nav_surface, out_dir=tmp_path) is None


def test_bot_raster_preview_export_artifact_preview_and_cross_project_sendable(client):
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds

    configure(client)
    ws = client.app.state.workspace
    proj_root = ws.require()

    # Create an experiment, observation, and a 4-band uint8 RGB+binary-mask GeoTIFF dataset
    exp = client.post(
        "/api/v1/experiments",
        json={"name": "2025邓州玉米试验", "code": "DZ2025", "crop": "玉米"},
    ).json()
    obs = ws.add(
        "observation",
        {"name": "2025邓州玉米 2025-06-27", "code": "R01", "observed_at": "2025-06-27"},
        parent_id=exp["id"],
    )

    ds_id = "01M8TESTRGBDATASET00000001"
    rasters_dir = proj_root / "rasters"
    rasters_dir.mkdir(parents=True, exist_ok=True)
    tif_path = rasters_dir / f"{ds_id}.tif"

    h, w = 160, 120
    red = np.full((h, w), 95, dtype="uint8")
    green = np.full((h, w), 168, dtype="uint8")
    blue = np.full((h, w), 72, dtype="uint8")
    mask = np.full((h, w), 255, dtype="uint8")
    mask[:12, :] = 0  # binary mask collar in band 4!
    with rasterio.open(
        tif_path,
        "w",
        driver="GTiff",
        height=h,
        width=w,
        count=4,
        dtype="uint8",
        crs="EPSG:32649",
        transform=from_bounds(586965.0, 3618824.0, 587030.0, 3618936.0, w, h),
    ) as dst:
        dst.write(red, 1)
        dst.write(green, 2)
        dst.write(blue, 3)
        dst.write(mask, 4)

    ws.add(
        "dataset",
        {
            "name": "20250627RGB",
            "kind": "raster",
            "crs": "EPSG:32649",
            "metadata": {"width": w, "height": h, "count": 4, "dtype": "uint8", "data_role": "rgb"},
        },
        parent_id=obs["id"],
        identifier=ds_id,
    )

    # 1. `inspect_project_overview` includes per-observation `datasets` with `data_role`
    ov = client.app.state.bot_service.delegations.inspect_project_overview()
    obs_entry = next(o for o in ov["observations"] if o["id"] == obs["id"])
    assert any(d["id"] == ds_id and d["data_role"] == "rgb" for d in obs_entry["datasets"])

    # 2. Personal Bot exports RGB preview JPEG directly in 1 tool call & registers image artifact
    preview_returns: list[dict] = []

    async def bot_preview_script(messages, _info):
        has_ret = any(isinstance(p, ToolReturnPart) for p in messages[-1].parts)
        if not has_ret:
            yield {
                0: DeltaToolCall(
                    name="export_project_raster_preview",
                    json_args=json.dumps({
                        "observation_id": obs["id"],
                        "data_role": "rgb",
                        "format": "jpg",
                        "max_side": 800,
                    }),
                    tool_call_id="call-export-rgb-1",
                )
            }
        else:
            ret_content = _tool_returns(messages)[-1].content
            preview_returns.append(ret_content if isinstance(ret_content, dict) else json.loads(str(ret_content)))
            yield "已导出 2025-06-27 RGB 真彩色预览图。"

    _install_runtime_model(client.app.state.home_runtime, bot_preview_script)
    r_run = client.post(
        "/api/v1/agent/runs",
        headers={"X-Agent-Scope": "home"},
        json={"request_id": "bot-rgb-prev-1", "prompt": "给我导出 06-27 观测的 RGB 预览图"},
    )
    assert r_run.status_code == 202, r_run.text
    settled = _wait_scoped_run(client, r_run.json()["id"], scope="home")
    assert settled["status"] == "completed"
    assert preview_returns
    exported = preview_returns[0]
    assert exported["format"] == "jpg"
    assert exported["mask_band_excluded"] is True
    art_id = exported["artifact_id"]
    assert exported["openui_image_src"] == f"artifact:{art_id}"

    # 3. Frontend OpenUI `Image("artifact:<id>")` & Electron shell `local-file` endpoints work on JPEG artifacts!
    png_resp = client.get(
        f"/api/v1/agent/artifacts/{art_id}/preview.png?max_side=512",
        headers={"X-Agent-Scope": "home"},
    )
    assert png_resp.status_code == 200, png_resp.text
    assert png_resp.headers["content-type"] == "image/png"
    assert png_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    local_resp = client.get(
        f"/api/v1/agent/artifacts/{art_id}/local-file",
        headers={"X-Agent-Scope": "home"},
    )
    assert local_resp.status_code == 200, local_resp.text
    assert local_resp.json()["name"].endswith(".jpg")

    # 4. `resolve_sendable_file` resolves both `artifact:<id>` AND `<project>/outputs/*.jpg`!
    bot_svc = client.app.state.bot_service
    assert bot_svc.resolve_sendable_file(art_id).is_file()
    out_dir = proj_root / "outputs"
    out_dir.mkdir(exist_ok=True)
    custom_jpg = out_dir / "dengzhou_custom_preview.jpg"
    custom_jpg.write_bytes(Path(local_resp.json()["path"]).read_bytes())
    assert bot_svc.resolve_sendable_file(str(custom_jpg)).resolve() == custom_jpg.resolve()
    assert bot_svc.resolve_sendable_file("outputs/dengzhou_custom_preview.jpg").resolve() == custom_jpg.resolve()


def test_wechat_cdn_upload_retries_transient_urlerror_and_sends_preview_before_text(client, tmp_path, monkeypatch):
    import asyncio
    import urllib.error

    from PIL import Image

    import app.agent.channels.wechat_ilink as wx_mod
    from app.agent.artifacts import register_file
    from app.agent.channels.base import InboundChannelBatch, InboundChannelItem

    configure(client)
    bot_svc = client.app.state.bot_service
    wechat = bot_svc.wechat
    assert wx_mod._is_wechat_domestic_host("https://novac2c.cdn.weixin.qq.com/c2c/upload?foo=1")
    assert wx_mod._is_wechat_domestic_host("https://ilinkai.weixin.qq.com/ilink/bot/sendmessage")
    assert not wx_mod._is_wechat_domestic_host("https://huggingface.co/api/models")

    wechat._save_session({"bot_token": "tok-test", "login_at": 1700000000, "token_expired": False})
    wechat._save_owners("owner@im.wechat", {"owner@im.wechat"})

    sent_items: list[dict] = []

    def fake_api_call(method, path, body=None, *, token=None, timeout=40.0, qr_status=False):
        if path == "ilink/bot/getuploadurl":
            return {"upload_full_url": "https://novac2c.cdn.weixin.qq.com/c2c/upload?encrypted_query_param=abc"}
        if path == "ilink/bot/sendmessage":
            sent_items.append(body["msg"]["item_list"][0])
            return {"ret": 0, "code": 0, "message_id": f"m-{len(sent_items)}"}
        return {"ret": 0, "code": 0}

    wechat._http_transport = fake_api_call

    cdn_attempts = 0

    class _FakeCdnResp:
        headers = {"x-encrypted-param": "dl-param-ok"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def flaky_open(req, *, timeout):
        nonlocal cdn_attempts
        cdn_attempts += 1
        if cdn_attempts == 1:
            raise urllib.error.URLError("ConnectionResetError(10054, '远程主机强迫关闭了一个现有的连接')")
        return _FakeCdnResp()

    monkeypatch.setattr(wx_mod, "_open_wechat_url", flaky_open)
    monkeypatch.setattr(wx_mod.time, "sleep", lambda _s: None)

    # Mock Bot run that registers an image_preview JPEG artifact and replies with text
    jpg_file = tmp_path / "sample_rgb.jpg"
    Image.new("RGB", (64, 64), (40, 120, 60)).save(jpg_file, format="JPEG")

    async def bot_img_reply_script(messages, _info):
        has_ret = any(isinstance(p, ToolReturnPart) for p in messages[-1].parts)
        if not has_ret:
            # Copy into bot workspace results/previews and publish_file_artifact
            bot_ws_dir = bot_svc.bot_runtime.ws.require()
            dest = bot_ws_dir / "results" / "previews" / "sample_rgb.jpg"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(jpg_file.read_bytes())
            # Find active run id from bot_runtime
            active_run_id = next(iter(bot_svc.bot_runtime.active.keys()))
            register_file(bot_svc.bot_runtime.ws, active_run_id, dest, "image_preview")
        yield "预览图已发到上方。"

    _install_runtime_model(client.app.state.home_runtime, bot_img_reply_script)

    batch = InboundChannelBatch(
        channel="wechat_ilink",
        sender_id="owner@im.wechat",
        context_token="ctx-fresh-1",
        first_message_id="wx-msg-9001",
        items=[
            InboundChannelItem(
                channel="wechat_ilink",
                message_id="wx-msg-9001",
                sender_id="owner@im.wechat",
                kind="text",
                text="发预览图",
                received_at=1700000001.0,
            ),
        ],
    )
    asyncio.run(bot_svc.handle_inbound_channel_batch(batch))

    assert cdn_attempts == 2, "Expected retry after first transient URLError"
    assert len(sent_items) == 2, sent_items
    # Image item (type 2) is delivered BEFORE text item (type 1)!
    assert sent_items[0]["type"] == 2
    assert sent_items[1]["type"] == 1
    assert "预览图已发到上方" in sent_items[1]["text_item"]["text"]


def test_non_vision_model_strips_checkpoint_binary_content_and_hides_vision_tools(client, tmp_path):
    from PIL import Image
    from pydantic_ai.messages import BinaryContent, ModelRequest, UserPromptPart

    from app.agent.artifacts import register_file
    from app.agent.persistence import strip_vision_parts

    # 1. `strip_vision_parts` removes BinaryContent from restored checkpoints while preserving text
    poisoned = [
        ModelRequest(
            parts=[
                UserPromptPart(
                    content=[
                        "2025邓州玉米_第3期vs第4期_RGB对比.jpg preview",
                        BinaryContent(data=b"\x89PNG\r\n\x1a\nfake", media_type="image/png"),
                    ],
                )
            ]
        )
    ]
    cleaned = strip_vision_parts(poisoned)
    assert len(cleaned) == 1
    part = cleaned[0].parts[0]
    assert isinstance(part, UserPromptPart)
    assert isinstance(part.content, str)
    assert "2025邓州玉米_第3期vs第4期_RGB对比.jpg preview" in part.content
    assert "已省略" in part.content

    # 2. Non-vision Bot toolsets do NOT expose `view_project_image`, while `vision=True` does
    bot_svc = client.app.state.bot_service
    non_vision_names = {
        name for ts in bot_svc.toolsets(read_only=False, vision=False) for name in ts.tools
    }
    vision_names = {
        name for ts in bot_svc.toolsets(read_only=False, vision=True) for name in ts.tools
    }
    assert "view_project_image" not in non_vision_names
    assert "publish_project_deliverable" in non_vision_names
    assert "view_project_image" in vision_names

    # 3. Cross-project `artifact:<id>` created inside a project workspace previews cleanly in `home` scope!
    proj_ws = client.app.state.workspace
    proj_img = proj_ws.require() / "results" / "previews" / "cmp.jpg"
    proj_img.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (48, 32), (100, 160, 80)).save(proj_img, format="JPEG")
    proj_art = register_file(proj_ws, "run-proj-cmp", proj_img, "image_preview")

    r_prev = client.get(
        f"/api/v1/agent/artifacts/{proj_art['id']}/preview.png?max_side=256",
        headers={"X-Agent-Scope": "home"},
    )
    assert r_prev.status_code == 200, r_prev.text
    assert r_prev.content.startswith(b"\x89PNG\r\n\x1a\n")




def test_non_vision_guard_strips_images_returned_during_the_same_run():
    from pydantic_ai import Agent, BinaryContent, ToolReturn
    from pydantic_ai.capabilities import ProcessHistory
    from pydantic_ai.messages import (
        ImageUrl,
        ModelRequest,
        ModelResponse,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
    )
    from pydantic_ai.models.function import FunctionModel

    from app.agent.persistence import strip_vision_parts

    # Multimodal tool-return content is stripped as well as user-prompt parts.
    tool_return = ModelRequest(parts=[ToolReturnPart(
        tool_name="mcp_image", tool_call_id="c1",
        content=["meta", ImageUrl(url="https://example.invalid/a.png")],
    )])
    stripped = strip_vision_parts([tool_return])[0].parts[0]
    assert stripped.content[0] == "meta" and "已省略" in stripped.content[1]

    seen: list[list] = []

    def respond(messages, _info):
        seen.append(messages)
        if len(seen) == 1:
            return ModelResponse(parts=[ToolCallPart(tool_name="snap", args={}, tool_call_id="snap-1")])
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(respond), capabilities=[ProcessHistory(strip_vision_parts)])

    @agent.tool_plain
    def snap():
        return ToolReturn(return_value={"status": "image_loaded"},
                          content=["shot", BinaryContent(data=b"\xff\xd8fake", media_type="image/jpeg")])

    result = agent.run_sync("look")
    assert result.output == "done"
    for history in (seen[-1], result.all_messages()):
        assert not any(
            isinstance(item, (BinaryContent, ImageUrl))
            for message in history for part in message.parts
            for item in (part.content if isinstance(getattr(part, "content", None), list) else [])
        )
