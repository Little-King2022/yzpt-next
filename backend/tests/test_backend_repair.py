"""Real staged source edits, idle fences and independent rollback on isolated files."""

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


def test_managed_harness_stages_exact_draft_and_sends_durable_diff(isolated_source, tmp_path, capsys):
    journal = isolated_source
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
                    "path": path, "old_text": "answer = 1", "new_text": "answer = 2",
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
        assert journal.source(PATH).read_bytes() == BASE
        events, _ = agui_events(client, run["id"])
        changes = [event["content"] for event in events if event.get("activityType") == "yzpt.code_change"]
        assert [item["operation"] for item in changes] == ["write", "edit", "edit"]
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
    assert journal.source(PATH).read_bytes() == PATCH
    assert journal.record(identifier)["state"] == "applied"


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
