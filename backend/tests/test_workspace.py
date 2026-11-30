import os
import shutil
import sqlite3
from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest

from app.agent.home import recent_projects
from app.agent.projects import project_tools, read_project
from app.core import (
    Access,
    Settings,
    UserError,
    explicit_source_directories,
    inside,
    merge_params,
    sqlite_readonly_uri,
    uid,
)
from app.db import Workspace


def test_security(client, tmp_path):
    assert client.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/v1/grants", json={"path": str(tmp_path)}).status_code == 403
    source = tmp_path / "只读数据源"
    source.mkdir()
    granted = client.post(
        "/api/v1/grants", headers={"X-Desktop-Key": "desktop-test"},
        json={"path": str(source), "mode": "source"},
    )
    assert granted.json() == {"granted": True, "mode": "source"}
    assert client.app.state.access.selected_source(str(source)) == source.resolve()
    with pytest.raises(UserError):
        client.app.state.access.selected(str(source))
    assert client.post("/api/v1/workspace/open", json={"path": str(tmp_path)}).status_code == 403
    with pytest.raises(Exception, match="文件路径超出工作区"):
        inside(tmp_path, "../outside")
    assert (
        client.get("/health", headers={"Origin": "https://evil.example"}).headers.get(
            "access-control-allow-origin"
        )
        is None
    )


def test_prompt_source_grant_is_directory_only_and_never_generic(tmp_path):
    source = tmp_path / "用户 数据"
    source.mkdir()
    access = Access()
    detected = explicit_source_directories(f"请导入 {source}")
    assert detected == [source.resolve()]
    access.grant_source(str(detected[0]))
    assert access.selected_source(str(source)) == source.resolve()
    with pytest.raises(UserError, match="文件对话框"):
        access.selected(str(source))
    ordinary = source / "file.txt"
    ordinary.write_text("x", encoding="utf-8")
    with pytest.raises(UserError, match="数据源路径必须是文件夹"):
        access.grant_source(str(ordinary))


def test_prompt_source_grant_stops_at_chinese_sentence_punctuation(tmp_path):
    source = tmp_path / "用户 数据集"
    source.mkdir()
    prompt = f"导入 {source}，先检查并导入，暂不训练。"

    assert explicit_source_directories(prompt) == [source.resolve()]


def test_prompt_source_does_not_follow_directory_link(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("当前系统不允许创建目录链接")
    assert explicit_source_directories(f'导入 "{link}"') == []
    with pytest.raises(UserError, match="不能是链接"):
        Access().grant_source(str(link))


def test_workspace_relocation(client, tmp_path):
    root = client.app.state.workspace.require()
    assert (root / "yzpt.db").exists()
    assert client.post("/api/v1/workspace/close").status_code == 200
    reserved = "?" if os.name != "nt" else ""
    destination = tmp_path / f"移动后的 项目 #100%2F{reserved}"
    shutil.copytree(root, destination)
    client.app.state.access.grant(str(destination))
    reopened = client.post("/api/v1/workspace/open", json={"path": str(destination)})
    assert reopened.status_code == 200
    assert reopened.json()["project"]["name"] == "测试项目"
    assert client.get("/api/v1/settings").json()["recent"][0] == str(destination)
    assert read_project(destination).name == "测试项目"
    assert recent_projects(client.app.state.workspace.settings)[0]["available"]


def test_windows_sqlite_uri_path_format():
    assert sqlite_readonly_uri(PureWindowsPath("C:/Trial #1/100%/yzpt.db")) == (
        "file:C:/Trial%20%231/100%25/yzpt.db?mode=ro"
    )
    assert sqlite_readonly_uri(PureWindowsPath("//server/share/Trial #1/yzpt.db")) == (
        "file:////server/share/Trial%20%231/yzpt.db?mode=ro"
    )


def test_open_recovers_when_readonly_wal_cannot_open(client, monkeypatch):
    root = client.app.state.workspace.require()
    assert client.post("/api/v1/workspace/close").status_code == 200
    original_connect = sqlite3.connect
    readonly_uri = sqlite_readonly_uri(root / "yzpt.db")
    recovery_connections = []

    class UnavailableWAL(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            error = sqlite3.OperationalError("unable to open database file")
            error.sqlite_errorcode = sqlite3.SQLITE_CANTOPEN
            error.sqlite_errorname = "SQLITE_CANTOPEN"
            raise error

    def connect(database, *args, **kwargs):
        if database == readonly_uri:
            return original_connect(database, *args, factory=UnavailableWAL, **kwargs)
        if database == readonly_uri.removesuffix("ro") + "rw":
            recovery_connections.append(database)
        return original_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    response = client.post("/api/v1/workspace/open", json={"path": str(root)})
    assert response.status_code == 200, response.text
    assert response.json()["project"]["name"] == "测试项目"
    assert len(recovery_connections) == 1


def test_workspace_path_resolution_and_registered_file_reveal(client, tmp_path):
    ws = client.app.state.workspace
    root = ws.require()
    target = root / "results" / "测试 成果 #100%.csv"
    target.touch()
    legacy = r"results\测试 成果 #100%.csv"
    assert inside(root, legacy) == inside(root, target.relative_to(root).as_posix()) == target
    assert inside(root, str(target)) == target
    outside = [r"..\outside", r"\rooted", "C:relative"]
    if os.name != "nt":
        outside.extend([r"C:\outside", r"\\server\share\report"])
    for reference in outside:
        with pytest.raises(UserError, match="文件路径超出工作区"):
            inside(root, reference)
    endpoint = "/api/v1/workspace/result-file"
    params = {"path": legacy, "workspace_path": str(root)}
    assert client.get(endpoint, params=params).status_code == 404
    ws.add("artifact", {"path_rel": target.relative_to(root).as_posix()})
    assert client.get(endpoint, params=params).json() == {"path": str(target)}
    assert client.get(endpoint, params=params | {"workspace_path": str(tmp_path)}).status_code == 409
    assert client.get(endpoint, params=params | {"path": str(tmp_path)}).status_code == 403
    target.unlink()
    assert client.get(endpoint, params=params).status_code == 404


def test_workspace_path_rejects_symlink_to_sibling(tmp_path):
    root = tmp_path / "project"
    sibling = tmp_path / "project-sibling"
    root.mkdir()
    sibling.mkdir()
    try:
        (root / "link").symlink_to(sibling, target_is_directory=True)
    except OSError:
        pytest.skip("Creating symbolic links requires local privileges")
    with pytest.raises(UserError, match="文件路径超出工作区"):
        inside(root, r"link\report.csv")


def test_workspace_absolute_paths_follow_filesystem_name_equivalence(tmp_path):
    root = (tmp_path / "项目 Café").resolve()
    root.mkdir()
    for alias in ("项目 CAFÉ", "项目 Cafe\u0301"):
        alternate = root.with_name(alias)
        if alternate.is_dir():
            assert inside(root, str(alternate / "新成果.csv")) == root / "新成果.csv"
        else:
            alternate.mkdir()
            with pytest.raises(UserError, match="文件路径超出工作区"):
                inside(root, str(alternate / "新成果.csv"))


def test_home_cannot_remove_open_project_via_path_alias(client):
    project = client.app.state.workspace
    home = client.app.state.home_runtime.ws.ensure()
    root = project.require()
    alias = root.parent.with_name(root.parent.name.swapcase()) / root.name
    if not alias.exists():
        alias = root / ".." / root.name
    assert read_project(alias, open_path=root).is_open
    tools = project_tools(home.settings, home=True, project_workspace=project)
    ctx = SimpleNamespace(deps=SimpleNamespace(check_binding=lambda: None, workspace=home))
    requested = tools.tools["open_project"].function(ctx, str(alias))
    assert requested["path"] == str(root)
    with pytest.raises(UserError) as denied:
        tools.tools["delete_project"].function(ctx, str(alias), "测试项目")
    assert denied.value.code == "project_open"
    assert (root / "yzpt.db").is_file()


@pytest.mark.skipif(os.name == "nt", reason="Backslash is a separator on Windows")
def test_backslash_in_existing_macos_filename(tmp_path):
    target = tmp_path / r"资料\原件.txt"
    target.touch()
    assert inside(tmp_path, target.name) == target


def test_non_workspace_preserves_current(client, tmp_path):
    original = client.get("/api/v1/workspace").json()
    client.app.state.access.grant(str(tmp_path))
    assert client.post("/api/v1/workspace/open", json={"path": str(tmp_path)}).status_code == 400
    assert client.get("/api/v1/workspace").json() == original


def test_workspace_bootstrap_only_restores_the_saved_observation(client, observation):
    ws = client.app.state.workspace
    active = observation["observation"]["id"]
    other = ws.add("observation", {"name": "另一观测"}, observation["experiment"]["id"])
    ws.add("dataset", {"kind": "table"}, other["id"])
    raster = ws.add("dataset", {"kind": "raster", "thumbnail_rel": "thumbnails/preview.png"}, active)
    state = {"observation_id": active, "dataset_id": raster["id"], "map_view": {
        "center": [10, 20], "resolution": 2, "rotation": 0.4,
    }}
    client.put("/api/v1/view-state", json=state).raise_for_status()

    result = client.get("/api/v1/workspace/bootstrap")
    result.raise_for_status()
    context = result.json()
    assert context["project"] == client.get("/api/v1/workspace").json()["project"]
    assert context["observations"] == client.get("/api/v1/observations").json()
    assert [item["id"] for item in context["fields"]] == [observation["field"]["id"]]
    assert [item["id"] for item in context["datasets"]] == [raster["id"]]
    assert context["preview_dataset_id"] == raster["id"]
    assert context["view_state"]["map_view"] == state["map_view"]
    assert context["cursor"] > 0
    snapshot = client.get("/api/v1/jobs/snapshot").json()
    assert snapshot == {
        "path": context["path"], "workspace_epoch": ws.epoch, "cursor": context["cursor"], "jobs": [],
    }

    client.post("/api/v1/workspace/close").raise_for_status()
    empty = client.get("/api/v1/workspace/bootstrap").json()
    assert empty["path"] is None and empty["cursor"] == 0
    assert empty["experiments"] == empty["observations"] == empty["datasets"] == []


def test_failed_workspace_recovery_keeps_previous_binding(client, tmp_path, monkeypatch):
    current = client.app.state.workspace
    original = current.binding()
    candidate = Workspace(Settings(tmp_path / "target-config"))
    target = tmp_path / "另一 项目"
    candidate.create(target, {"name": "目标项目", "region_code": "320682"})
    candidate.close()

    def fail_recovery(_workspace):
        raise UserError("测试恢复失败", "restore_failed", 409)

    monkeypatch.setattr(Workspace, "reconcile_interrupted", fail_recovery)
    client.app.state.access.grant(str(target))
    response = client.post("/api/v1/workspace/open", json={"path": str(target)})
    assert response.json()["code"] == "restore_failed"
    assert current.binding() == original
    assert current.settings.read()["last_workspace"] == original["path"]


def test_readiness_check_does_not_run_hardware_probe(client, monkeypatch):
    calls = []

    def probe():
        calls.append(True)
        return {"device": "test"}

    monkeypatch.setattr("app.api.gpu_info", probe)
    result = client.get("/health", params={"probe_gpu": "false"}).json()
    assert result["workspace"] == str(client.app.state.workspace.path)
    assert result["status"] == "ready" and result["gpu"] == {}
    assert not calls
    assert client.get("/health").json()["gpu"]["device"] == "test"
    assert calls == [True]


def test_crud_and_inheritance(client, observation):
    obs = observation["observation"]
    effective = client.get(f"/api/v1/effective-params/observation/{obs['id']}").json()
    assert effective["values"] == {"soil": {"ph": 6.5, "type": "clay"}, "density": 2}
    assert effective["sources"] == {
        "soil.ph": "experiment",
        "soil.type": "project",
        "density": "observation",
    }
    assert (
        client.delete(f"/api/v1/experiments/{observation['experiment']['id']}").status_code == 409
    )
    assert (
        client.post("/api/v1/experiments", json={"code": "RGT01", "name": "重复"}).status_code
        == 409
    )
    assert (
        client.post("/api/v1/experiments", json={"code": "OTHER", "name": "可删除"}).status_code
        == 200
    )
    experiment = client.get("/api/v1/experiments").json()[-1]
    assert client.delete(f"/api/v1/experiments/{experiment['id']}").status_code == 200


@pytest.mark.parametrize("region", ["123", "abcdef", "3206820"])
def test_validation(client, tmp_path, region):
    response = client.post(
        "/api/v1/workspace/create",
        json={"path": str(tmp_path), "name": "X", "code": "X", "region_code": region},
    )
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"


def test_merge_replaces_dictionary():
    result = merge_params(("project", {"a": {"x": 1}}), ("experiment", {"a": 2}))
    assert result == {"values": {"a": 2}, "sources": {"a": "experiment"}}


def test_ulid():
    identifiers = [uid() for _ in range(100)]
    assert len(set(identifiers)) == 100
    assert all(len(value) == 26 for value in identifiers)


def test_independent_databases_migrate_concurrently(tmp_path):
    import threading

    from sqlalchemy import inspect

    settings = Settings(tmp_path / "config")
    workspaces = [Workspace(settings) for _ in range(4)]
    barrier = threading.Barrier(len(workspaces))
    errors = []

    def migrate(workspace, index):
        try:
            path = tmp_path / f"项目 {index}"
            path.mkdir()
            workspace.connect(path)
            barrier.wait()
            workspace.migrate()
        except Exception as error:  # collected for the assertion below
            errors.append(error)

    threads = [threading.Thread(target=migrate, args=(item, index)) for index, item in enumerate(workspaces)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert errors == []
    for workspace in workspaces:
        assert "plot" in inspect(workspace.engine).get_table_names()
        workspace.engine.dispose()
