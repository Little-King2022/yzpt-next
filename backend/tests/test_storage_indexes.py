from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

import pytest
from sqlalchemy import event, select

from app.core import Settings, UserError
from app.db import APPLICATION_EVENT_FILTER, Entity, RunEvent, Workspace, json_text
from app.jobs import Events, WorkerProgress, worker
from app.services.phenotyping import publish_measurements


@pytest.fixture
def workspace(tmp_path):
    workspace = Workspace(Settings(tmp_path / "设置"))
    workspace.create(tmp_path / "中文 数据", {"name": "存储测试", "region_code": "320682"})
    yield workspace
    workspace.close()


def test_connections_reuse_across_threads_and_close_releases_handles(workspace, tmp_path):
    opened = []
    event.listen(workspace.engine, "connect", lambda connection, _: opened.append(connection))
    identifier = workspace.binding()["workspace_id"]
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: workspace.get("project", identifier)["id"], range(20)))
    assert results == [identifier] * 20
    assert not opened
    with workspace.engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA synchronous").scalar() == 2
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar() == 10000
    root = workspace.require()
    workspace.close()
    moved = tmp_path / "已移动 数据"
    root.rename(moved)
    workspace.open(moved)
    assert workspace.binding()["workspace_id"] == identifier


def test_reentrant_sessions_do_not_exhaust_retained_connection_pool(workspace):
    with ExitStack() as stack:
        for _ in range(12):
            session = stack.enter_context(workspace.session())
            assert session.scalar(select(Entity.id).where(Entity.kind == "project"))
    assert workspace.engine.pool.checkedout() == 0


def test_application_event_replay_filters_before_paging_and_preserves_envelope(workspace):
    with workspace.session() as session:
        session.add_all(RunEvent(run_id="run", data={
            "type": "agui", "payload": {"delta": str(index)}, "run_id": "run",
        }) for index in range(1200))
        session.add(RunEvent(run_id="run", data={
            "type": "tool.finished", "payload": {"id": "tool"}, "run_id": "run",
            "workspace_id": "project", "at": "2026-12-08",
        }))
    events = Events()
    events.attach(workspace)
    actual = events.after(0, include_run_frames=False)
    item = next(item for item in actual if item["event"] == "tool.finished")
    assert item["data"] == {"id": "tool"}
    assert item["_envelope"]["workspace_id"] == "project"
    assert not events.after(item["id"], include_run_frames=False)
    assert len(events.after(0)) == 1000
    query = select(RunEvent).where(RunEvent.event_id > 0, APPLICATION_EVENT_FILTER).order_by(
        RunEvent.event_id,
    ).limit(1000)
    with workspace.engine.connect() as connection:
        sql = str(query.compile(connection, compile_kwargs={"literal_binds": True}))
        plan = connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql).all()
        assert "ix_run_event_application" in str(plan)


def test_indexed_event_type_query_uses_literal_json_path(workspace):
    query = select(RunEvent).where(RunEvent.run_id == "run", json_text(RunEvent.data, "type") == "agui")
    with workspace.engine.connect() as connection:
        compiled = query.compile(connection)
        plan = connection.exec_driver_sql("EXPLAIN QUERY PLAN " + str(compiled),
            tuple(compiled.params[key] for key in compiled.positiontup)).all()
        assert "ix_run_event_run_type" in str(plan)


def test_application_event_filter_without_workspace():
    events = Events()
    events.emit("agui", {"delta": "one"})
    events.emit("job.updated", {"progress": 0.5})
    assert [item["event"] for item in events.after(0)] == ["agui", "job.updated"]
    filtered = events.after(0, include_run_frames=False)
    assert [item["event"] for item in filtered] == ["job.updated"]
    assert not events.after(filtered[-1]["id"], include_run_frames=False)


def test_worker_progress_preserves_phases_and_flushes_latest(monkeypatch):
    import queue

    clock = [1.0]
    monkeypatch.setattr("app.jobs.time.monotonic", lambda: clock[0])
    messages = queue.Queue()
    progress = WorkerProgress(messages)
    progress(0.01, "开始")
    progress(0.02, "开始")
    progress(0.2, "统计")
    progress(0.3, "统计")
    clock[0] += 0.11
    progress(0.4, "统计")
    progress(0.5, "统计")
    progress.flush()
    progress.flush()
    progress(1.0, "统计")
    actual = []
    while not messages.empty():
        actual.append(messages.get_nowait()[1])
    assert actual == [
        {"progress": 0.01, "message": "开始"},
        {"progress": 0.2, "message": "统计"},
        {"progress": 0.4, "message": "统计"},
        {"progress": 0.5, "message": "统计"},
        {"progress": 1.0, "message": "统计"},
    ]


@pytest.mark.parametrize("fails", [False, True])
def test_worker_flushes_final_progress_before_result_or_error(monkeypatch, tmp_path, fails):
    import queue

    def run(_root, _params, progress):
        progress(0.1, "统计")
        progress(0.2, "统计")
        if fails:
            raise UserError("输入错误", "invalid_input")
        return {"value": 1}

    monkeypatch.setattr("app.phenotyping.run", run)
    monkeypatch.setattr("app.jobs.configure_worker_environment", lambda *_args: None)
    monkeypatch.setattr("app.jobs.time.monotonic", lambda: 1.0)
    messages = queue.Queue()
    worker("phenotyping", str(tmp_path), {}, messages)
    assert messages.get_nowait() == ("progress", {"progress": 0.1, "message": "统计"})
    assert messages.get_nowait() == ("progress", {"progress": 0.2, "message": "统计"})
    assert messages.get_nowait()[0] == ("error" if fails else "result")
    assert messages.empty()


def test_measurement_publication_batches_queries_and_keeps_conflicts(workspace):
    def payload(count):
        return {"algorithm_run": {"id": "algorithm", "job_id": "job", "observation_id": "obs"},
                "measurements": [{"id": f"measurement-{index}", "job_id": "job",
                                  "observation_id": "obs"} for index in range(count)]}

    statements = []
    event.listen(workspace.engine, "before_cursor_execute",
                 lambda _c, _u, statement, _p, _x, _m: statements.append(statement))
    with workspace.session() as session:
        publish_measurements(workspace, session, "job", {}, payload(1100))
    assert sum(statement.lstrip().startswith("SELECT") for statement in statements) == 3
    with workspace.session() as session:
        publish_measurements(workspace, session, "job", {}, payload(1100))
        assert len(list(session.scalars(select(Entity).where(Entity.kind == "trait_measurement")))) == 1100
    conflict = payload(1)
    conflict["measurements"][0]["id"] = "algorithm"
    with pytest.raises(UserError, match="测量记录编号冲突"), workspace.session() as session:
        publish_measurements(workspace, session, "job", {}, conflict)
    with pytest.raises(UserError, match="测量记录编号冲突"), workspace.session() as session:
        publish_measurements(workspace, session, "other-job", {}, payload(1))
