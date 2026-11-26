import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.agent.live_model import LiveModelAttempt, LiveModelFrames
from app.agent.repository import AgentRepository
from app.core import Settings, UserError
from app.db import MODEL_FRAME_PENDING, RunEvent, Workspace
from app.jobs import Events, Jobs


def workspace_at(path):
    workspace = Workspace(Settings(path.parent / "settings"))
    workspace.create(path, {"name": "真实持久记录测试", "region_code": "320682"})
    return workspace


def test_live_frame_is_resolvable_during_commit_and_after_eviction(tmp_path, monkeypatch):
    ws = workspace_at(tmp_path / "live")
    repository = AgentRepository(ws)
    run = repository.create_run("live", {"prompt": "回放"}, {})
    run_id = run["id"]
    live = LiveModelFrames(repository)
    attempt = LiveModelAttempt(live, run, show_reasoning=False, hide_identifiers=False)
    draft = {"type": "TEXT_MESSAGE_CONTENT", "messageId": "live-message", "delta": "实时回复"}
    attempt._send(draft)
    identifier = attempt.frame_ids[0]
    expected = [live.pending[identifier]]
    settle = repository.settle_model_frames

    def settle_with_reader(run_id, frames):
        assert repository.list_events(run_id, after=identifier - 1)[0]["type"] == MODEL_FRAME_PENDING
        assert live.events(run_id, after=identifier - 1) == expected
        settle(run_id, frames)
        assert live.events(run_id, after=identifier - 1) == expected

    monkeypatch.setattr(repository, "settle_model_frames", settle_with_reader)
    attempt.settle(accepted=True)
    assert identifier not in live.pending
    assert live.events(run_id, after=identifier - 1) == expected
    assert live.events(run_id, after=identifier) == []
    ws.close()


def test_live_reader_stops_before_unresolved_cursor_and_recovers_on_reread(tmp_path):
    ws = workspace_at(tmp_path / "reserved")
    repository = AgentRepository(ws)
    run = repository.create_run("reserved", {"prompt": "回放"}, {})
    run_id = run["id"]
    live = LiveModelFrames(repository)
    first = repository.append_event(run_id, "agui", {"type": "TEXT_MESSAGE_START", "messageId": "live-message"})
    reserved = repository.append_event(run_id, MODEL_FRAME_PENDING, {})
    last = repository.append_event(run_id, "agui", {"type": "TEXT_MESSAGE_END", "messageId": "live-message"})

    assert live.events(run_id, after=first["event_id"] - 1) == [first]
    assert live.events(run_id, after=first["event_id"]) == []
    frame = reserved | {"type": "agui", "payload": {
        "type": "TEXT_MESSAGE_CONTENT", "messageId": "live-message", "delta": "已补齐",
    }}
    repository.settle_model_frames(run_id, [frame])
    assert live.events(run_id, after=first["event_id"]) == [frame, last]
    ws.close()


def test_run_replay_after_reopen_and_epoch_guard(tmp_path):
    ws = workspace_at(tmp_path / "中文 工作区")
    repo = AgentRepository(ws)
    payload = {"prompt": "读取观测", "context": {"revision": 1}}
    run = repo.create_run("request-1", payload, {})
    binding = ws.binding()
    event = repo.append_event(run["id"], "text.delta", {"delta": "实测"})
    ws.close()
    ws.open(tmp_path / "中文 工作区")
    repeated = repo.create_run("request-1", payload | {"context": {"revision": 2}}, {})
    assert repeated["id"] == run["id"] and repeated["status"] == "interrupted"
    assert repeated["context"]["revision"] == 1
    assert repo.list_events(run["id"], after=event["event_id"])[0]["type"] == "agent.state_changed"
    with pytest.raises(UserError, match="上下文已失效"):
        repo.update_run(run["id"], status="completed")
    with pytest.raises(UserError):
        ws.assert_binding(binding)
    with pytest.raises(UserError) as conflict:
        repo.create_run("request-1", {"prompt": "不同目标"}, {})
    assert conflict.value.status == 409
    ws.close()


def test_controls_and_successor_are_durable_and_unique(tmp_path):
    ws = workspace_at(tmp_path / "controls")
    repo = AgentRepository(ws)
    run = repo.create_run("start", {"prompt": "分析"}, {})
    repo.request_control(run["id"], "pause", "pause")
    repo.acknowledge_control(run["id"], "pause", state_changes={"status": "paused"})
    repo.request_control(run["id"], "continue-a", "continue")
    repo.request_control(run["id"], "continue-b", "continue")

    def resume(request):
        other = Workspace(ws.settings)
        other.connect(ws.require())
        try:
            return AgentRepository(other).create_successor(run["id"], request)
        finally:
            other.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        successors = list(pool.map(resume, ["continue-a", "continue-b"]))
    assert successors[0]["id"] == successors[1]["id"]
    assert len(repo.list_runs()) == 2
    event_count = len(repo.list_events(run["id"]))
    assert repo.create_successor(run["id"], "continue-a")["id"] == successors[0]["id"]
    assert len(repo.list_events(run["id"])) == event_count
    repo.request_control(successors[0]["id"], "later-pause", "pause")
    repo.request_control(successors[0]["id"], "cancel", "cancel")
    assert (
        repo.request_control(successors[0]["id"], "later-pause", "pause")["outcome"] == "superseded"
    )
    ws.close()
    ws.open(tmp_path / "controls")
    assert repo.request_control(successors[0]["id"], "cancel", "cancel")["status"] == "acknowledged"
    assert repo.get_run(successors[0]["id"])["status"] == "cancelled"
    ws.close()


def test_checkpoint_version_is_checked(tmp_path):
    ws = workspace_at(tmp_path / "checkpoint")
    repo = AgentRepository(ws)
    run = repo.create_run("start", {"prompt": "分析"}, {})
    repo.save_messages(run["id"], "pydantic-ai/unknown", [{"kind": "request"}])
    with pytest.raises(UserError) as invalid:
        repo.load_messages(run["id"])
    assert invalid.value.code == "checkpoint_incompatible"
    ws.close()


def test_native_job_retry_after_response_loss_and_reopen(tmp_path):
    ws = workspace_at(tmp_path / "真实 原生任务")
    jobs = Jobs(ws, Events())
    params = {"run_id": "job-run", "language": "python", "script": "print('真实作业')"}
    accepted = jobs.submit("native_exec", "原生执行", params, operation_key="intent-1")
    deadline = time.monotonic() + 20
    while jobs.active and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not jobs.active
    identifier = accepted["id"]
    assert ws.get("job", identifier)["data"]["state"] == "succeeded"
    jobs.shutdown()
    ws.close()
    ws.open(tmp_path / "真实 原生任务")
    restarted = Jobs(ws, Events())
    retry = restarted.submit("native_exec", "原生执行", params, operation_key="intent-1")
    assert retry["id"] == identifier and retry["state"] == "succeeded"
    assert not restarted.active
    assert len(list(ws.require().glob("results/agent/job-run/*/execution.json"))) == 1
    assert len(ws.list("job")) == 1
    finished = [
        event
        for event in restarted.events.after(0)
        if event["event"] == "job.finished" and event["data"]["id"] == identifier
    ]
    assert len(finished) == 1
    assert finished[0]["data"]["message"] == "已完成"
    artifacts = ws.list("artifact")
    assert artifacts and all(item["data"]["sha256"] for item in artifacts)
    manifest = next(ws.require().glob("results/agent/job-run/*/execution.json"))
    assert json.loads(manifest.read_text("utf-8"))["job_id"] == identifier
    with pytest.raises(UserError) as conflict:
        restarted.submit(
            "native_exec", "不同参数", params | {"script": "print(2)"}, operation_key="intent-1"
        )
    assert conflict.value.code == "operation_conflict"
    ws.close()


def test_0001_upgrade_backup_failure_restore_and_relocation(tmp_path, monkeypatch):
    root = tmp_path / "旧版 项目"
    ws = workspace_at(root)
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "app/migrations"))
    with ws.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0001")
    ws.close()
    original_upgrade = command.upgrade

    def failed_upgrade(config, target):
        connection = config.attributes["connection"]
        connection.exec_driver_sql("CREATE TABLE must_rollback (value TEXT)")
        raise RuntimeError("injected migration failure")

    monkeypatch.setattr(command, "upgrade", failed_upgrade)
    with pytest.raises(RuntimeError):
        ws.open(root)
    with sqlite3.connect(root / "yzpt.db") as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0001"
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name='must_rollback'"
        ).fetchone()
    backups = list(root.glob("yzpt.backup-*.db"))
    assert backups
    with sqlite3.connect(backups[0]) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0001"
    monkeypatch.setattr(command, "upgrade", original_upgrade)
    ws.open(root)
    original_id = ws.binding()["workspace_id"]
    ws.close()
    relocated = tmp_path / "升级后 移动"
    shutil.copytree(root, relocated)
    ws.open(relocated)
    assert ws.binding()["workspace_id"] == original_id
    with sqlite3.connect(relocated / "yzpt.db") as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0002"
    ws.close()


@pytest.mark.parametrize("point", ["before_registration", "after_commit"])
def test_publication_crash_reconciles_files_and_database(tmp_path, point):
    root = tmp_path / "发布 中文项目"
    ws = workspace_at(root)
    job = ws.add(
        "job",
        {
            "id": "publish-job",
            "type": "preprocess",
            "state": "running",
            "params": {"observation_id": "observation"},
            "publication_state": "accepted",
        },
        identifier="publish-job",
    )
    (root / "rasters/result.txt").write_text("old", encoding="utf-8")
    staging = root / "cache/publish-job"
    staging.mkdir()
    (staging / "new.txt").write_text("new", encoding="utf-8")
    ws.close()
    script = tmp_path / "发布 中断.py"
    script.write_text(
        """import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from app.core import Settings
from app.db import Workspace
from app.jobs import Jobs, Events
import app.jobs as jobs_module
root = Path(sys.argv[2])
point = sys.argv[3]
ws = Workspace(Settings(root.parent / 'child-settings'))
ws.connect(root)
jobs = Jobs(ws, Events())
if point == 'before_registration':
    ws.audit = lambda *args, **kwargs: os._exit(91)
else:
    original = jobs_module.write_journal
    def crash_after_commit(path, data):
        if data['phase'] == 'published':
            os._exit(91)
        return original(path, data)
    jobs_module.write_journal = crash_after_commit
import threading
control = {'root': root, 'binding': ws.binding(), 'cancel': threading.Event()}
data = ws.get('job', 'publish-job')['data']
payload = {'datasets': [{'id': 'new-dataset', 'name': '新结果', 'kind': 'raster',
                        'path_rel': 'rasters/result.txt'}],
           'staged': {'cache/publish-job/new.txt': 'rasters/result.txt'}}
jobs._publish('publish-job', control, data, payload)
""",
        encoding="utf-8",
    )
    outcome = subprocess.run(
        [sys.executable, str(script), str(Path(__file__).parents[1]), str(root), point],
        env=os.environ | {"PYTHONUTF8": "1"},
        capture_output=True,
        timeout=20,
    )
    assert outcome.returncode == 91, outcome.stderr.decode(errors="replace")
    ws.open(root)
    final = ws.get("job", job["id"])["data"]
    journal = json.loads(
        (root / "results/job-publication/publish-job/publication.json").read_text("utf-8")
    )
    if point == "before_registration":
        assert final["state"] == "failed"
        assert (root / "rasters/result.txt").read_text("utf-8") == "old"
        assert not ws.list("dataset")
        assert journal["phase"] == "unfinished"
        assert list((root / "results/job-publication/publish-job").glob("unfinished-*"))
    else:
        assert final["state"] == "succeeded"
        assert (root / "rasters/result.txt").read_text("utf-8") == "new"
        assert ws.get("dataset", "new-dataset")
        assert journal["phase"] == "published"
        with ws.session() as session:
            assert any(
                row.data["type"] == "job.finished" for row in session.scalars(select(RunEvent))
            )
        assert ws.list("artifact")[0]["data"]["validation_state"] == "validated"
    ws.close()


def test_publication_cancellation_restores_previous_files(tmp_path):
    import threading

    root = tmp_path / "publish-cancel"
    ws = workspace_at(root)
    ws.add(
        "job",
        {
            "id": "cancel-job",
            "type": "preprocess",
            "state": "running",
            "params": {"observation_id": "observation"},
            "publication_state": "accepted",
        },
        identifier="cancel-job",
    )
    (root / "rasters/result.txt").write_text("original", encoding="utf-8")
    (root / "cache/cancel-job").mkdir()
    (root / "cache/cancel-job/new.txt").write_text("replacement", encoding="utf-8")
    cancel = threading.Event()
    original_audit = ws.audit

    def cancel_during_registration(*args, **kwargs):
        original_audit(*args, **kwargs)
        cancel.set()

    ws.audit = cancel_during_registration
    with pytest.raises(UserError):
        Jobs(ws, Events())._publish(
            "cancel-job",
            {
                "root": root,
                "binding": ws.binding(),
                "cancel": cancel,
            },
            ws.get("job", "cancel-job")["data"],
            {
                "datasets": [
                    {
                        "id": "cancelled-output",
                        "name": "取消结果",
                        "kind": "raster",
                        "path_rel": "rasters/result.txt",
                    }
                ],
                "staged": {"cache/cancel-job/new.txt": "rasters/result.txt"},
            },
        )
    assert not ws.list("dataset") and not ws.list("artifact")
    assert (root / "rasters/result.txt").read_text("utf-8") == "original"
    assert ws.get("job", "cancel-job")["data"]["state"] == "running"
    ws.close()


def test_events_survive_backend_restart(tmp_path):
    root = tmp_path / "events"
    ws = workspace_at(root)
    events = Events()
    events.attach(ws)
    events.emit("job.updated", {"id": "real-record", "state": "running"})
    cursor = events.after(0)[-1]["id"]
    ws.close()
    ws.open(root)
    restored = Events()
    restored.attach(ws)
    persisted = [item for item in restored.after(0) if item["event"] == "job.updated"]
    assert [item["data"]["id"] for item in persisted] == ["real-record"]
    assert persisted[0]["id"] == cursor
    assert not restored.after(cursor)
    ws.close()


def test_sessions_preserve_titles_and_input_inbox_is_consumed_once(tmp_path):
    root = tmp_path / "sessions"
    ws = workspace_at(root)
    repo = AgentRepository(ws)
    root_run = repo.create_run("root", {"prompt": "检查数据"}, {})
    session_id = root_run["conversation_id"]
    repo.rename_session(session_id, "六月数据质量")
    repo.create_run(
        "child",
        {
            "prompt": "独立复核",
            "conversation_id": session_id,
            "parent_run_id": root_run["id"],
            "root_run_id": root_run["id"],
        },
        {},
    )
    assert repo.list_sessions()[0]["current_run_id"] == root_run["id"]
    first = repo.queue_input(root_run["id"], "input-1", "使用第二波段")
    assert first["status"] == "pending"
    assert repo.queue_input(root_run["id"], "input-1", "使用第二波段") == first
    assert repo.consume_inputs(root_run["id"]) == [
        {"request_id": "input-1", "prompt": "使用第二波段"}
    ]
    assert not repo.consume_inputs(root_run["id"])
    assert (
        len(
            [
                event
                for event in repo.list_events(root_run["id"])
                if event["type"] == "input.received"
            ]
        )
        == 1
    )
    repo.queue_input(root_run["id"], "input-2", "继续分析")
    repo.request_control(root_run["id"], "cancel", "cancel")
    assert not repo.consume_inputs(root_run["id"])
    ws.close()
    ws.open(root)
    restored = repo.list_sessions()[0]
    assert restored["title"] == "六月数据质量"
    assert repo.get_run(root_run["id"])["status"] == "cancelled"
    assert (
        repo.request_control(root_run["id"], "input-2", "input", {"prompt": "继续分析"})["outcome"]
        == "superseded"
    )
    ws.close()


def test_cleanup_failure_retains_ownership_until_shutdown_reaps(tmp_path, monkeypatch):
    import psutil

    ws = workspace_at(tmp_path / "cleanup-failure")
    jobs = Jobs(ws, Events())
    accepted = jobs.submit(
        "native_exec",
        "回收故障",
        {
            "run_id": "reap",
            "script": "import time\nprint('ready', flush=True)\ntime.sleep(60)",
            "timeout_seconds": 60,
        },
    )
    identifier = accepted["id"]
    control = jobs.active[identifier]
    deadline = time.monotonic() + 15
    manifests = []
    while time.monotonic() < deadline:
        manifests = list(ws.require().glob("results/agent/reap/*/execution.json"))
        if manifests:
            directory = manifests[0].parent
            if (directory / "stdout.log").exists() and "ready" in (
                directory / "stdout.log"
            ).read_text("utf-8"):
                break
        time.sleep(0.05)
    assert manifests
    process = control["process"]
    original_terminate = process.terminate
    original_cancel = control["native_cancel"].set

    def fail_terminate():
        raise OSError("injected process termination failure")

    # Force the supervisor down the termination fallback.
    monkeypatch.setattr(control["native_cancel"], "set", lambda: None)
    monkeypatch.setattr(process, "terminate", fail_terminate)
    try:
        jobs.cancel(identifier)
        control["thread"].join(timeout=5)
        assert not control["thread"].is_alive()
        assert identifier in jobs.active and process.is_alive()
        assert ws.get("job", identifier)["data"]["supervisor_state"] == "cleanup_pending"
        assert ws.get("job", identifier)["data"]["state"] == "running"
        assert not [event for event in jobs.events.after(0) if event["event"] == "job.finished"]
        with pytest.raises(UserError) as pending:
            jobs.shutdown()
        assert pending.value.code == "jobs_shutdown_pending"
        assert identifier in jobs.active
        with pytest.raises(UserError) as stopping:
            jobs.submit("native_exec", "禁止新调度", {"run_id": "late", "script": "pass"})
        assert stopping.value.code == "jobs_stopping"
    finally:
        monkeypatch.setattr(process, "terminate", original_terminate)
        monkeypatch.setattr(control["native_cancel"], "set", original_cancel)
        jobs.shutdown()
    assert not jobs.active
    assert ws.get("job", identifier)["data"]["state"] == "cancelled"
    execution = json.loads(manifests[0].read_text("utf-8"))
    assert execution["state"] == "cancelled"
    assert not psutil.pid_exists(execution["pid"])
    assert len([event for event in jobs.events.after(0) if event["event"] == "job.finished"]) == 1
    ws.close()
