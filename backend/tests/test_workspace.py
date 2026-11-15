# SPDX-License-Identifier: AGPL-3.0-only
import shutil

import pytest

from app.core import inside, merge_params, uid


def test_security(client, tmp_path):
    assert client.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/v1/grants", json={"path": str(tmp_path)}).status_code == 403
    assert client.post("/api/v1/workspace/open", json={"path": str(tmp_path)}).status_code == 403
    with pytest.raises(Exception, match="文件路径超出工作区"):
        inside(tmp_path, "../outside")
    assert (
        client.get("/health", headers={"Origin": "https://evil.example"}).headers.get(
            "access-control-allow-origin"
        )
        is None
    )


def test_workspace_relocation(client, tmp_path):
    root = client.app.state.workspace.require()
    assert (root / "yzpt.db").exists()
    assert client.post("/api/v1/workspace/close").status_code == 200
    destination = tmp_path / "移动后的 项目"
    shutil.copytree(root, destination)
    client.app.state.access.grant(str(destination))
    reopened = client.post("/api/v1/workspace/open", json={"path": str(destination)})
    assert reopened.status_code == 200
    assert reopened.json()["project"]["name"] == "测试项目"
    assert client.get("/api/v1/settings").json()["recent"][0] == str(destination)


def test_non_workspace_preserves_current(client, tmp_path):
    original = client.get("/api/v1/workspace").json()
    client.app.state.access.grant(str(tmp_path))
    assert client.post("/api/v1/workspace/open", json={"path": str(tmp_path)}).status_code == 400
    assert client.get("/api/v1/workspace").json() == original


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
