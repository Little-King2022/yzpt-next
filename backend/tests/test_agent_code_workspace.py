"""Exercise the installed Harness FileSystem through the live app and draft API."""

from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import agui_events, install_model, tool_results


def test_harness_edits_use_diagnostics_hashes_and_persist_diff(client):
    configure(client)
    stage = 0
    path = "中文 草稿.py"
    invalid = "value = 1\nvalue = 1\nprint(\n"
    fixed = "value = 1\nvalue = 2\nprint(value)\n"

    async def stream(messages, info):
        nonlocal stage
        stage += 1
        results = {part.tool_call_id: part for part in tool_results(messages)}
        if stage == 1:
            assert "code_edit_file" not in {entry.name for entry in info.function_tools}
            yield tool("load_capability", {"id": "code_workspace"}, "load-code")
        elif stage == 2:
            yield tool("code_write_file", {"path": path, "content": invalid}, "write-code")
        elif stage == 3:
            written = results["write-code"].content
            assert written["diagnostics"][0]["line"] == 3
            yield tool("code_edit_file", {
                "path": path, "old_text": "value = 1", "new_text": "value = 2",
                "expected_hash": written["content_hash"],
            }, "ambiguous-edit")
        elif stage == 4:
            assert results["ambiguous-edit"].outcome == "retried"
            yield tool("code_read_file", {"path": path}, "read-code")
        elif stage == 5:
            assert "print(" in str(results["read-code"].content)
            yield tool("code_edit_file", {
                "path": path, "replacements": [
                    {"old_text": "value = 1\nvalue = 1", "new_text": "value = 1\nvalue = 2"},
                    {"old_text": "print(", "new_text": "print(value)"},
                ], "expected_hash": results["write-code"].content["content_hash"],
            }, "edit-code")
        else:
            assert results["edit-code"].content["diagnostics"] == []
            yield "代码已更新"

    install_model(client, stream)
    run = wait_run(client, start(client, prompt="起草并修改脚本")["id"])
    events, _ = agui_events(client, run["id"])
    assert run["status"] == "completed", (stage, run.get("error_code"), events[-5:])
    changes = [event["content"] for event in events if event.get("activityType") == "yzpt.code_change"]
    assert [change["operation"] for change in changes] == ["write", "edit"]
    assert "+print(value)" in changes[1]["diff"]
    assert changes[1]["path"] == path and not changes[1]["truncated"]

    route = f"/api/v1/agent/sessions/{run['conversation_id']}/code-draft"
    fetched = client.get(route, params={"path": path})
    assert fetched.status_code == 200, fetched.text
    draft = fetched.json()
    assert draft["source"] == fixed and draft["content_hash"] == changes[1]["content_hash"]
    update = {"path": path, "source": "print('人工修改')\n", "expected_hash": draft["content_hash"]}
    saved = client.put(route, json=update)
    assert saved.status_code == 200 and saved.json()["source"] == update["source"]
    assert client.put(route, json=update).status_code == 409
    assert client.get(route, params={"path": "../yzpt.db"}).status_code == 403
    assert client.get(route, params={"path": "C:/extern.py"}).status_code == 403


def test_read_only_code_capability_omits_file_mutations(client):
    configure(client)
    runtime = client.app.state.agent_runtime
    runtime.settings.write({"agent_read_only": True})
    seen = []

    async def stream(messages, info):
        if tool_results(messages):
            seen.extend(entry.name for entry in info.function_tools)
            yield "已查看可用工具"
        else:
            yield tool("load_capability", {"id": "code_workspace"}, "load-read-only")

    install_model(client, stream)
    run = wait_run(client, start(client, prompt="检查可用代码工具")["id"])
    assert run["status"] == "completed", run
    assert "code_read_file" in seen and "code_search_files" in seen
    assert not {"code_write_file", "code_edit_file", "code_create_directory",
                "code_copy_file", "code_move_file", "code_delete_file"}.intersection(seen)


def test_transfer_and_trash_drafts_keep_revision_and_never_overwrite(client, monkeypatch, tmp_path):
    from app.capabilities import file_removal

    configure(client)
    stage = 0
    source, copied, moved = "中文 草稿.py", "副本/旧名称.py", "副本/新名称.py"
    trash = tmp_path / "草稿回收路径"
    monkeypatch.setattr(file_removal, "move_to_system_trash", lambda path: path.rename(trash))

    async def stream(messages, _info):
        nonlocal stage
        stage += 1
        results = {part.tool_call_id: part for part in tool_results(messages)}
        if stage == 1:
            yield tool("load_capability", {"id": "code_workspace"}, "load-code")
        elif stage == 2:
            yield tool("code_write_file", {"path": source, "content": "value = '试验'\n"}, "source")
        elif stage == 3:
            yield tool("code_copy_file", {"path": source, "destination": copied,
                                          "expected_hash": "0" * 64}, "stale")
        elif stage == 4:
            assert results["stale"].outcome == "failed"
            yield tool("code_copy_file", {"path": source, "destination": copied,
                                          "expected_hash": results["source"].content["content_hash"][:12]}, "copy")
        elif stage == 5:
            assert results["copy"].content["path"] == copied
            yield tool("code_move_file", {"path": copied, "destination": source,
                                          "expected_hash": results["copy"].content["content_hash"]}, "collision")
        elif stage == 6:
            assert results["collision"].outcome == "failed"
            yield tool("code_move_file", {"path": copied, "destination": moved,
                                          "expected_hash": results["copy"].content["content_hash"]}, "move")
        elif stage == 7:
            assert results["move"].content["path"] == moved
            yield tool("code_delete_file", {"path": moved, "mode": "permanent",
                                            "expected_hash": results["move"].content["content_hash"]}, "denied")
        elif stage == 8:
            assert results["denied"].outcome == "denied"
            yield tool("code_delete_file", {"path": moved,
                                            "expected_hash": results["move"].content["content_hash"]}, "trash")
        else:
            assert results["trash"].content["mode"] == "trash"
            yield "草稿已整理"

    install_model(client, stream)
    waiting = wait_run(client, start(client, prompt="整理当前会话代码草稿")["id"])
    assert waiting["status"] == "waiting_approval", waiting
    assert waiting["pending_approvals"][0]["metadata"] == {"action": "permanent_delete", "paths": [moved]}
    decision = client.post(f"/api/v1/agent/runs/{waiting['id']}:approve", json={
        "request_id": "keep-draft",
        "decisions": [{"tool_call_id": "denied", "approved": False}],
    })
    assert decision.status_code == 202, decision.text
    run = wait_run(client, decision.json()["id"])
    events = agui_events(client, waiting["id"])[0] + agui_events(client, run["id"])[0]
    assert run["status"] == "completed", (stage, run.get("error_code"), events[-5:])
    changes = [event["content"] for event in events if event.get("activityType") == "yzpt.code_change"]
    actions = [(change["file_action"], change.get("source_path"), change["path"])
               for change in changes if "file_action" in change]
    assert actions == [("copy", source, copied), ("move", copied, moved), ("delete", None, moved)]
    assert changes[-1]["editable"] is False

    route = f"/api/v1/agent/sessions/{run['conversation_id']}/code-draft"
    assert client.get(route, params={"path": copied}).status_code == 404
    assert client.get(route, params={"path": moved}).status_code == 404
    old = client.get(route, params={"path": source}).json()
    assert trash.read_text(encoding="utf-8") == old["source"] == "value = '试验'\n"
