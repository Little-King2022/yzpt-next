from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from app.core import Settings, UserError
from app.db import Workspace
from app.demo import DemoService, is_demo_session_path


class IdleGate:
    busy = False

    def require_idle(self):
        if self.busy:
            raise UserError("任务仍在运行", "busy", 409)


def snapshot(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


@pytest.fixture
def demo(tmp_path):
    seed = tmp_path / "真实演示种子"
    source = Workspace(Settings(tmp_path / "source-config"))
    source.create(seed, {"name": "种子项目", "region_code": "320902"})
    experiment = source.add("experiment", {"name": "小麦实验"})
    sensor = source.list("sensor")[0]
    observation = source.add("observation", {"name": "五月观测", "observed_at": "2025-05-10T00:00:00Z",
        "sensor_profile_id": sensor["id"]}, experiment["id"])
    with rasterio.open(seed / "rasters/input.tif", "w", driver="GTiff", count=1, width=2,
                       height=2, dtype="uint8", crs="EPSG:32650", transform=from_origin(500000, 3300000, 1, 1)) as target:
        target.write(np.array([[1, 2], [3, 4]], dtype="uint8"), 1)
    dataset = source.add("dataset", {"name": "输入影像", "kind": "raster",
        "path_rel": "rasters/input.tif", "meta": {"source_path": "E:/原始资料/input.tif"}}, observation["id"])
    source.add("draft", {"collection": {"type": "FeatureCollection", "features": []}}, observation["id"])
    source.close()
    (seed / "cache/private-cache.txt").write_text("cache", encoding="utf-8")
    (seed / "plots/edit-draft.json").write_text("{}", encoding="utf-8")
    journal = seed / "results/job-publication/old/publication.json"
    journal.parent.mkdir(parents=True)
    journal.write_text('{"phase":"produced","job_id":"missing"}', encoding="utf-8")
    (seed / "demo-manifest.json").write_text(json.dumps({"schema_version": 1,
        "name": "盐城小麦 · 测试种子", "version": "1.0.0", "source_project": "只读来源",
        "scenes": [{"id": "map", "observation_id": observation["id"], "dataset_id": dataset["id"],
                    "available": True}, {"id": "agentic", "available": False}]}, ensure_ascii=False), encoding="utf-8")
    settings = Settings(tmp_path / "app-config")
    settings.write({"demo_seed_path": str(seed)})
    workspace = Workspace(settings)
    original = tmp_path / "用户 原项目"
    workspace.create(original, {"name": "原项目", "region_code": "320902"})
    gates = [IdleGate(), IdleGate(), IdleGate()]
    service = DemoService(workspace, settings, *gates)
    yield service, seed, original, dataset, gates
    workspace.close()


def test_enter_reset_exit_copies_real_files_and_preserves_source(demo):
    service, seed, original, dataset, _ = demo
    before = snapshot(seed)
    recent = service.settings.read()["recent"]
    state = service.enter()
    first = Path(state.workspace.path)
    assert state.active and state.available and state.scenes[0].available
    assert first != seed and is_demo_session_path(service.settings, first)
    assert (first / "rasters/input.tif").read_bytes() == (seed / "rasters/input.tif").read_bytes()
    assert (first / "rasters/input.tif").stat().st_ino != (seed / "rasters/input.tif").stat().st_ino
    assert not (first / "cache/private-cache.txt").exists()
    assert not (first / "plots/edit-draft.json").exists()
    assert not (first / "results/job-publication").exists()
    assert service.ws.list("draft") == []
    assert service.ws.get("dataset", dataset["id"])["data"]["meta"]["source_path"] == "E:/原始资料/input.tif"
    (first / "rasters/input.tif").write_bytes(b"user edit in session")
    second = Path(service.reset().workspace.path)
    assert second != first
    assert (first / "rasters/input.tif").read_bytes() == b"user edit in session"
    assert (second / "rasters/input.tif").read_bytes() == (seed / "rasters/input.tif").read_bytes()
    exited = service.exit()
    assert not exited.active and Path(exited.workspace.path) == original
    assert service.settings.read()["recent"] == recent
    assert snapshot(seed) == before


def test_session_restart_recovers_and_stale_marker_does_not_capture_another_project(demo):
    service, _, original, _, gates = demo
    entered = service.enter()
    recent = service.settings.read()["recent"]
    service.ws.close()
    restored = Workspace(service.settings)
    restored.open(Path(service.settings.read()["last_workspace"]))
    restarted = DemoService(restored, service.settings, *gates)
    assert restarted.state().active
    assert restarted.state().workspace.path == entered.workspace.path
    assert service.settings.read()["recent"] == recent
    restored.open(original)
    assert not restarted.state().active
    assert restarted.exit().workspace.path == str(original)
    restored.close()


def test_missing_seed_busy_runtime_and_inflight_seed_are_rejected(demo):
    service, seed, original, _, gates = demo
    service.settings.write({"demo_seed_path": str(seed / "missing")})
    assert not service.state().available
    with pytest.raises(UserError) as missing:
        service.enter()
    assert missing.value.code == "demo_unavailable"
    service.settings.write({"demo_seed_path": str(seed)})
    gates[2].busy = True
    with pytest.raises(UserError) as busy:
        service.enter()
    assert busy.value.code == "busy"
    gates[2].busy = False
    with sqlite3.connect(seed / "yzpt.db") as connection:
        connection.execute("INSERT INTO entity(id,kind,code,name,data,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                           ("running-job", "job", "", "作业", '{"state":"running"}', "now", "now"))
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    with pytest.raises(UserError) as in_flight:
        service.enter()
    assert in_flight.value.code == "demo_seed_busy"
    assert service.ws.path == original


def test_formal_path_escape_is_rejected_without_changing_current_workspace(demo):
    service, seed, original, dataset, _ = demo
    with sqlite3.connect(seed / "yzpt.db") as connection:
        data = json.loads(connection.execute("SELECT data FROM entity WHERE id=?", (dataset["id"],)).fetchone()[0])
        data["path_rel"] = "../outside.tif"
        connection.execute("UPDATE entity SET data=? WHERE id=?", (json.dumps(data), dataset["id"]))
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = snapshot(seed)
    with pytest.raises(UserError) as invalid:
        service.enter()
    assert invalid.value.code == "demo_unsafe_path"
    assert service.ws.path == original
    assert snapshot(seed) == before
    with sqlite3.connect(seed / "yzpt.db") as connection:
        data["path_rel"] = "rasters/input.tif"
        connection.execute("UPDATE entity SET data=? WHERE id=?", (json.dumps(data), dataset["id"]))
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    service.settings.directory = seed
    before = snapshot(seed)
    with pytest.raises(UserError, match="会话目录不能位于种子目录内") as recursive:
        service.enter()
    assert recursive.value.code == "demo_unsafe_path"
    assert not (seed / "demo/sessions").exists()
    assert snapshot(seed) == before


def test_failed_switch_restores_previous_workspace_and_settings(demo, monkeypatch):
    service, _, original, _, _ = demo
    before = service.settings.read()
    open_workspace = service.ws.open

    def fail_after_open(path):
        open_workspace(path)
        raise UserError("切换失败", "injected_switch_failure")

    monkeypatch.setattr(service.ws, "open", fail_after_open)
    with pytest.raises(UserError, match="切换失败"):
        service.enter()
    assert service.ws.path == original
    assert service.ws.list("project")[0]["name"] == "原项目"
    assert service.settings.read()["recent"] == before["recent"]
    assert service.settings.read()["last_workspace"] == before["last_workspace"]
    assert not service.state().active
    assert len(list((service.settings.directory / "demo/sessions").iterdir())) == 1
