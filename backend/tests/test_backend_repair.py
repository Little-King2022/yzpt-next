"""Real staged source edits, idle fences and independent rollback on isolated files."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import agui_events, install_model, tool_results

from app.agent import backend_repair
from app.api import create_app
from app.core import Settings, uid
from repair_supervisor import RepairError, RepairJournal

PATH = "app/probe.py"
BASE = b"answer = 1\n"
PATCH = b"answer = 2\n"
CRLF_BASE = b"first = 0\r\nanswer = 1\r\n"
CRLF_PATCH = b"first = 0\r\nanswer = 2\r\n"
AUTH = {"X-Desktop-Key": "maintenance-key"}


@pytest.fixture
def isolated_source(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_MANAGED_BACKEND", "1")
    root = tmp_path / "后端 源码"
    (root / "app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / PATH).write_bytes(BASE)
    journal = RepairJournal(root, tmp_path / "settings")
    monkeypatch.setattr(backend_repair, "journal", lambda _: journal)
    return journal


@pytest.mark.parametrize(("base", "old", "new", "patch"), [
    (BASE, "answer = 1", "answer = 2", PATCH),
    # Drafts are LF even for CRLF checkouts; staging restores the checkout's line endings.
    (CRLF_BASE, "first = 0\nanswer = 1", "first = 0\nanswer = 2", CRLF_PATCH),
], ids=["lf", "crlf"])
def test_managed_harness_stages_exact_draft_and_sends_durable_diff(
        isolated_source, tmp_path, capsys, base, old, new, patch):
    journal = isolated_source
    journal.source(PATH).write_bytes(base)
    settings = Settings(tmp_path / "settings")
    app = create_app("auth", "maintenance-key", settings)
    project = str(tmp_path / "中文 项目")
    with TestClient(app, headers={"Authorization": "Bearer auth"}) as client:
        app.state.access.grant(project)
        created = client.post("/api/v1/workspace/create", json={
            "path": project, "region_code": "320682", "name": "修订验收项目",
        })
        assert created.status_code == 200, created.text
        configure(client)
        calls = 0

        async def stream(messages, _info):
            nonlocal calls
            calls += 1
            results = {item.tool_call_id: item.content for item in tool_results(messages)}
            path = f"backend/{PATH}"
            if calls == 1:
                yield tool("discover_capabilities", {"capability_id": "backend_maintenance"}, "discover-repair")
            elif calls == 2:
                assert results["discover-repair"][0]["availability"] == "available"
                yield tool("load_capability", {"id": "backend_maintenance"}, "load-repair")
            elif calls == 3:
                yield tool("open_backend_source", {"path": path.replace("/", "\\")}, "open")
            elif calls == 4:
                assert results["open"]["draft_path"] == path
                yield tool("load_capability", {"id": "code_workspace"}, "load-code")
            elif calls == 5:
                yield tool("code_edit_file", {
                    "path": path, "old_text": old, "new_text": new,
                    "expected_hash": results["open"]["content_hash"],
                }, "edit")
            elif calls == 6:
                yield tool("stage_backend_repair", {
                    "files": [{"path": path.replace("/", "\\"), "expected_hash": results["edit"]["content_hash"]}],
                    "reason": "调整测试模块",
                }, "stage")
            else:
                assert results["stage"]["state"] == "queued"
                yield "修订已排队"

        install_model(client, stream)
        run = wait_run(client, start(client, prompt="修正后端测试模块")["id"])
        assert run["status"] == "completed", (calls, run)
        [identifier] = list(journal.ids())
        assert f"YZPT_MAINTENANCE_REQUEST={identifier}" in capsys.readouterr().out
        assert journal.source(PATH).read_bytes() == base
        events, _ = agui_events(client, run["id"])
        changes = [event["content"] for event in events if event.get("activityType") == "yzpt.code_change"]
        # Opening a source is not a change; only the draft edit and the staged repair show diffs.
        assert [item["operation"] for item in changes] == ["edit", "edit"]
        assert all(item["diff"] for item in changes)
        staged = changes[-1]
        assert staged["editable"] is False and staged["repair_state"] == "queued"
        assert f"+++ b/backend/{PATH}\n" in staged["diff"]
        assert "+answer = 2" in staged["diff"] and staged["repair_id"] == identifier

        status_url = f"/api/v1/agent/backend-repairs/{identifier}"
        assert client.get(status_url, params={"path": f"backend/{PATH}"}).json()["diff"] == staged["diff"]
        control = f"/internal/backend-maintenance/{identifier}"
        assert client.post(control + "/prepare").status_code == 403
        app.state.jobs.active["busy"] = {}
        try:
            assert client.post(control + "/prepare", headers=AUTH).status_code == 409
        finally:
            app.state.jobs.active.pop("busy")
        prepared = client.post(control + "/prepare", headers=AUTH)
        assert prepared.status_code == 200, prepared.text
        assert prepared.json()["workspace_path"] == project
        assert client.post(control + "/prepare", headers=AUTH).status_code == 200
        assert client.post("/api/v1/workspace/close").json()["code"] == "repair_draining"
        assert client.post(control + "/release", headers=AUTH).status_code == 200
        assert client.get("/api/v1/workspace").json()["path"] == project

    journal.apply(identifier)
    journal.verify(identifier)
    journal.commit(identifier)
    assert journal.source(PATH).read_bytes() == patch
    assert journal.record(identifier)["state"] == "applied"


def test_untouched_draft_follows_newer_checkout_on_reopen(isolated_source, tmp_path):
    import hashlib

    journal = isolated_source
    journal.source(PATH).write_bytes(CRLF_BASE)
    newer = b"first = 0\r\nanswer = 1\r\nextra = 3\r\n"
    app = create_app("auth", "maintenance-key", Settings(tmp_path / "settings"))
    project = str(tmp_path / "中文 项目")
    with TestClient(app, headers={"Authorization": "Bearer auth"}) as client:
        app.state.access.grant(project)
        assert client.post("/api/v1/workspace/create", json={
            "path": project, "region_code": "320682", "name": "修订验收项目",
        }).status_code == 200
        configure(client)
        calls = 0

        async def stream(messages, _info):
            nonlocal calls
            calls += 1
            results = {item.tool_call_id: item.content for item in tool_results(messages)}
            if calls == 1:
                yield tool("load_capability", {"id": "backend_maintenance"}, "load-repair")
            elif calls == 2:
                yield tool("open_backend_source", {"path": f"backend/{PATH}"}, "open")
            elif calls == 3:
                # Another change lands in the checkout; the draft was never edited.
                journal.source(PATH).write_bytes(newer)
                yield tool("open_backend_source", {"path": f"backend/{PATH}"}, "reopen")
            else:
                assert isinstance(results["reopen"], dict), results["reopen"]
                yield "已重新打开"

        install_model(client, stream)
        run = wait_run(client, start(client, prompt="重新打开源码")["id"])
        assert run["status"] == "completed", (calls, run)
        events, _ = agui_events(client, run["id"])
        assert not [event for event in events if event.get("activityType") == "yzpt.code_change"]
        messages = app.state.agent_runtime.repository.load_messages(run["id"])
        expected = hashlib.sha256(newer.replace(b"\r\n", b"\n")).hexdigest()
        assert expected in json.dumps(messages, ensure_ascii=False)


def test_failing_targeted_tests_restore_original_and_remove_new_file(isolated_source):
    journal = isolated_source
    identifier = uid()
    test = journal.backend / "tests/test_probe.py"
    test.write_text("def test_repair():\n    assert False\n", encoding="utf-8")
    new_path = "app/added.py"
    journal.stage(identifier, {}, {PATH: (BASE, PATCH), new_path: (None, b"added = True\n")},
                  ["tests/test_probe.py::test_repair"])
    journal.apply(identifier)
    assert journal.source(PATH).read_bytes() == PATCH
    assert journal.source(new_path).exists()
    with pytest.raises(RepairError, match="Targeted tests failed"):
        journal.verify(identifier)
    journal.rollback(identifier)
    journal.rollback(identifier)
    assert journal.source(PATH).read_bytes() == BASE
    assert not journal.source(new_path).exists()
    assert journal.record(identifier)["state"] == "rolled_back"
    assert "test_repair" in journal.record(identifier)["message"]


def test_recovery_is_hash_guarded_and_preserves_unrelated_edits(isolated_source):
    journal = isolated_source
    identifier = uid()
    journal.stage(identifier, {}, {PATH: (BASE, PATCH)}, [])
    journal.apply(identifier)
    journal.recover()
    assert journal.record(identifier)["state"] == "rolled_back"
    assert journal.source(PATH).read_bytes() == BASE
    identifier = uid()
    journal.stage(identifier, {}, {PATH: (BASE, PATCH)}, [])
    journal.source(PATH).write_bytes(b"answer = 3\n")
    with pytest.raises(RepairError, match="Source changed"):
        journal.apply(identifier)
    journal.rollback(identifier)
    assert journal.record(identifier)["state"] == "rejected"
    assert journal.source(PATH).read_bytes() == b"answer = 3\n"
    for target in ("../repair_supervisor.py", "repair_supervisor.py", "app/../file.py", "C:/app/hello.py"):
        with pytest.raises(RepairError):
            journal.source(target)


def test_desktop_source_is_hash_guarded_and_typechecked_without_build(isolated_source, monkeypatch):
    journal = isolated_source
    source = journal.root / "apps/desktop/src/views/Probe.vue"
    source.parent.mkdir(parents=True)
    before = b"<template><div /></template>\n"
    after = b"<template><main /></template>\n"
    source.write_bytes(before)
    identifier = uid()
    journal.stage(identifier, {}, {"apps/desktop/src/views/Probe.vue": (before, after)}, [])
    journal.apply(identifier)
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return type("Result", (), {"returncode": 0, "stdout": ""})()

    monkeypatch.setattr("repair_supervisor.subprocess.run", run)
    journal.verify(identifier)
    journal.commit(identifier)
    assert source.read_bytes() == after
    assert calls[0][0][-3:] == ["--filter", "@yzpt/desktop", "typecheck"]
    assert "build" not in calls[0][0]
    with pytest.raises(RepairError):
        journal.source("apps/desktop/package.json")
    with pytest.raises(RepairError):
        journal.source("apps/desktop/electron/main/backend.ts")


def test_managed_source_discovery_lists_finds_and_searches_without_checkout_guessing(isolated_source):
    journal = isolated_source
    dataset = journal.backend / "app/cv/dataset.py"
    dataset.parent.mkdir(parents=True)
    dataset.write_text("def inspect_source():\n    return 'paired masks'\n", encoding="utf-8")
    view = journal.root / "apps/desktop/src/modelops/DatasetPanel.vue"
    view.parent.mkdir(parents=True)
    view.write_text("<template><div>数据集</div></template>\n", encoding="utf-8")
    skill = journal.root / "resources/agent-skills/cv-model-ops/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Use inspect_source before import.\n", encoding="utf-8")
    launcher = journal.root / "apps/desktop/electron/main/backend.ts"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("const supervisor = true\n", encoding="utf-8")

    paths = backend_repair.managed_source_paths(journal)
    assert "backend/app/cv/dataset.py" in paths
    assert "apps/desktop/src/modelops/DatasetPanel.vue" in paths
    assert "resources/agent-skills/cv-model-ops/SKILL.md" in paths
    assert "apps/desktop/electron/main/backend.ts" not in paths

    listing = backend_repair.list_managed_sources(journal, "backend/app")
    assert {item["path"] for item in listing["entries"]} >= {"backend/app/cv", "backend/app/probe.py"}
    assert backend_repair.find_managed_sources(journal, "**/dataset.py") == [
        "backend/app/cv/dataset.py",
    ]
    hits = backend_repair.search_managed_sources(
        journal, "inspect_source", ["backend/app", "resources/agent-skills"],
    )
    assert [(item["path"], item["line"]) for item in hits] == [
        ("backend/app/cv/dataset.py", 1),
        ("resources/agent-skills/cv-model-ops/SKILL.md", 1),
    ]
    with pytest.raises(ValueError):
        backend_repair.search_managed_sources(journal, "secret", [".git"])


def test_release_candidate_keeps_original_route_contract(isolated_source, tmp_path, monkeypatch):
    journal = isolated_source
    identifier = uid()
    monkeypatch.setenv("YZPT_REPAIR_VERIFY", identifier)
    app = create_app("auth", "maintenance-key", Settings(tmp_path / "settings"))
    with TestClient(app, headers={"Authorization": "Bearer auth"}) as client:
        assert client.get("/health").json()["repair_id"] == identifier
        assert client.post("/api/v1/workspace/close").json()["code"] == "repair_draining"
        assert client.post(f"/internal/backend-maintenance/{identifier}/release", headers=AUTH).status_code == 200
        project = Path(tmp_path, "测试 校验")
        app.state.access.grant(str(project))
        assert client.post("/api/v1/workspace/create", json={
            "path": str(project), "region_code": "320682", "name": "测试",
        }).status_code == 200
        assert journal.source(PATH).read_bytes() == BASE


def test_applied_modelops_repair_automatically_continues_origin_run(isolated_source, tmp_path):
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    journal = isolated_source
    app = create_app("auth", "maintenance-key", Settings(tmp_path / "settings"))
    scoped = {"X-Agent-Scope": "modelops"}
    with TestClient(app, headers={"Authorization": "Bearer auth"}) as client:
        configure(client)
        runtime = app.state.modelops_runtime

        async def stream(_messages, _info):
            yield "已保留原任务"

        runtime.model_factory = lambda _config: FunctionModel(
            function=lambda *_: ModelResponse(parts=[TextPart("已保留原任务")]),
            stream_function=stream,
        )
        response = client.post("/api/v1/agent/runs", headers=scoped, json={
            "request_id": "repair-origin", "prompt": "导入数据并处理能力缺口",
        })
        assert response.status_code == 202, response.text
        origin_id = response.json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            origin = client.get(f"/api/v1/agent/runs/{origin_id}", headers=scoped).json()
            if origin["status"] not in {"queued", "running"}:
                break
            time.sleep(0.05)
        assert origin["status"] == "completed", origin
        identifier = uid()
        journal.stage(identifier, {
            "workspace_path": str(app.state.modelops_workspace.require()),
            "conversation_id": origin["conversation_id"], "run_id": origin_id,
            "reason": "补足通用导入能力", "rollback_of": None,
        }, {PATH: (BASE, PATCH)}, [])
        journal.apply(identifier)
        journal.verify(identifier)
        journal.commit(identifier)
        resumed = client.post(
            f"/internal/backend-maintenance/{identifier}/resume", headers=AUTH,
        )
        assert resumed.status_code == 200, resumed.text
        successor = client.get(
            f"/api/v1/agent/runs/{resumed.json()['run_id']}", headers=scoped,
        ).json()
        assert successor["conversation_id"] == origin["conversation_id"]
        assert successor["id"] != origin_id
