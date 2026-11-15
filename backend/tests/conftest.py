# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.core import Settings


@pytest.fixture
def client(tmp_path):
    app = create_app("test-token", "desktop-test", Settings(tmp_path / "settings"))
    with TestClient(app, headers={"Authorization": "Bearer test-token"}) as session:
        session.app.state.access.grant(str(tmp_path / "中文 工作区"))
        response = session.post(
            "/api/v1/workspace/create",
            json={
                "path": str(tmp_path / "中文 工作区"),
                "name": "测试项目",
                "code": "TEST",
                "region_code": "320682",
                "default_params": {"soil": {"ph": 7, "type": "clay"}, "density": 1},
            },
        )
        assert response.status_code == 200, response.text
        yield session


@pytest.fixture
def observation(client):
    experiment = client.post(
        "/api/v1/experiments",
        json={"code": "RGT01", "name": "测试实验", "params_override": {"soil": {"ph": 6.5}}},
    ).json()
    sensor = client.get("/api/v1/sensors").json()[0]
    observation = client.post(
        "/api/v1/observations",
        json={
            "experiment_id": experiment["id"],
            "code": "R01",
            "name": "测试观测",
            "observed_at": "2026-11-10T00:00:00Z",
            "sensor_profile_id": sensor["id"],
            "params_override": {"density": 2},
        },
    ).json()
    field = client.post(
        "/api/v1/fields",
        json={
            "observation_id": observation["id"],
            "code": "F01",
            "name": "测试田块",
            "crs": "EPSG:32650",
        },
    ).json()
    return {"experiment": experiment, "observation": observation, "sensor": sensor, "field": field}


def wait_job(client, identifier, timeout=40):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(job for job in client.get("/api/v1/jobs").json() if job["id"] == identifier)
        if (
            job["state"] in ("succeeded", "failed", "cancelled")
            and identifier not in client.app.state.jobs.active
        ):
            return job
        time.sleep(0.1)
    raise AssertionError("Job timed out")
