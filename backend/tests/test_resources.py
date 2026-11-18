import numpy as np
import pytest
import rasterio
from conftest import wait_job
from rasterio.transform import from_origin

from app import resources
from app.core import UserError


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("YZPT_JOB_GDAL_CACHE", raising=False)


@pytest.mark.parametrize(
    "total,available,slots,expected",
    [
        (65536, 40960, 2, 2048),
        (16384, 6144, 2, 448),
        (8192, 1024, 2, 256),
        (8192, 8192, 1, 768),
        (32768, 100, 2, 256),
        (65536, 100000, 1, 2048),
        (65536, 10000, 2, 704),
        (16384, 6144, 1, 896),
    ],
)
def test_auto_budget(monkeypatch, total, available, slots, expected):
    monkeypatch.setattr(resources, "memory", lambda: {"total_mb": total, "available_mb": available})
    result = resources.job_cache_budget({}, slots)
    assert result == {
        "mode": "auto",
        "mb": expected,
        "auto_mb": expected,
        "total_mb": total,
        "available_mb": available,
        "env_override": False,
    }
    assert result["mb"] % 64 == 0


@pytest.mark.parametrize(
    "value,expected",
    [
        (128, 128),
        (8192, 8192),
        (512, 512),
        (127, 128),
        (8193, 8192),
        (None, 448),
        (True, 448),
    ],
)
def test_manual_runtime_clamps(monkeypatch, value, expected):
    # Saved settings are validated by PUT /settings; at job start a stale or
    # out-of-range value is clamped (or falls back to auto) instead of failing jobs.
    monkeypatch.setattr(resources, "memory", lambda: {"total_mb": 16384, "available_mb": 6144})
    settings = {"jobs": {"gdal_cache_mode": "manual", "gdal_cache_mb": value}}
    result = resources.job_cache_budget(settings, 2)
    assert result["mb"] == expected and result["auto_mb"] == 448 and result["mode"] == "manual"


@pytest.mark.parametrize("value", [127, 8193, None, True])
def test_manual_validation_rejects(value):
    with pytest.raises(UserError, match="缓存大小超出范围"):
        resources.validate_job_settings(
            {"gdal_cache_mode": "manual", "gdal_cache_mb": value}, 16384
        )


def test_environment_precedence(monkeypatch):
    monkeypatch.setattr(resources, "memory", lambda: {"total_mb": 16384, "available_mb": 6144})
    monkeypatch.setenv("YZPT_JOB_GDAL_CACHE", "4096")
    for settings in ({}, {"jobs": {"gdal_cache_mode": "manual", "gdal_cache_mb": 512}}):
        result = resources.job_cache_budget(settings, 2)
        assert result["mb"] == 4096 and result["env_override"] and result["auto_mb"] == 448
    monkeypatch.setenv("YZPT_JOB_GDAL_CACHE", "bad")
    with pytest.raises(UserError, match="缓存环境变量无效"):
        resources.job_cache_budget({}, 2)


def test_resources_and_settings_api(client, monkeypatch):
    monkeypatch.setattr(resources, "memory", lambda: {"total_mb": 16384, "available_mb": 6144})
    assert client.get("/api/v1/settings").json()["jobs"] == {
        "gdal_cache_mode": "auto",
        "gdal_cache_mb": None,
    }
    response = client.get("/api/v1/system/resources")
    assert response.status_code == 200
    assert response.json() == {
        "total_mb": 16384,
        "available_mb": 6144,
        "cpu_slots": 2,
        "auto_cache_mb": 448,
        "effective_cache_mb": 448,
        "mode": "auto",
        "env_override": False,
    }
    for value in (127, 8193, None):
        response = client.put(
            "/api/v1/settings", json={"jobs": {"gdal_cache_mode": "manual", "gdal_cache_mb": value}}
        )
        assert response.status_code == 400 and response.json()["title"] == "缓存大小超出范围"
    response = client.put(
        "/api/v1/settings", json={"jobs": {"gdal_cache_mode": "manual", "gdal_cache_mb": 512}}
    )
    assert response.status_code == 200
    assert client.get("/api/v1/settings").json()["jobs"]["gdal_cache_mb"] == 512
    assert client.get("/api/v1/system/resources").json()["effective_cache_mb"] == 512
    monkeypatch.setenv("YZPT_JOB_GDAL_CACHE", "1024")
    result = client.get("/api/v1/system/resources").json()
    assert result["env_override"] and result["effective_cache_mb"] == 1024
    response = client.put(
        "/api/v1/settings", json={"jobs": {"gdal_cache_mode": "manual", "gdal_cache_mb": 9000}}
    )
    assert response.status_code == 400
    client.put(
        "/api/v1/settings", json={"jobs": {"gdal_cache_mode": "auto", "gdal_cache_mb": None}}
    )
    assert client.get("/api/v1/settings").json()["jobs"]["gdal_cache_mode"] == "auto"


def test_budget_is_computed_when_slot_becomes_available(client, observation, monkeypatch, tmp_path):
    current = {"total_mb": 16384, "available_mb": 6144}
    monkeypatch.setattr(resources, "memory", lambda: current.copy())
    source = tmp_path / "启动时 内存.tif"
    with rasterio.open(
        source,
        "w",
        driver="GTiff",
        width=32,
        height=32,
        count=1,
        dtype="uint16",
        crs="EPSG:32650",
        transform=from_origin(500000, 3300000, 1, 1),
    ) as dst:
        dst.write(np.ones((1, 32, 32), dtype="uint16"))
    client.app.state.access.grant(str(source))
    runner = client.app.state.jobs
    for _ in range(runner.cpu_slots):
        runner.slots.acquire()
    try:
        response = client.post(
            "/api/v1/datasets:import",
            json={"path": str(source), "observation_id": observation["observation"]["id"]},
        )
        assert response.status_code == 200
        identifier = response.json()["id"]
        assert response.json()["runtime"] is None
        current["available_mb"] = 8192
    finally:
        for _ in range(runner.cpu_slots):
            runner.slots.release()
    job = wait_job(client, identifier)
    assert job["state"] == "succeeded", job
    assert job["runtime"] == {
        "gdal_cache_mb": 576,
        "mode": "auto",
        "available_mb": 8192,
        "env_override": False,
    }
    assert job["params"]["_runtime"] == job["runtime"]


def test_backend_log_tail(client, tmp_path):
    from pathlib import Path

    directory = tmp_path / "settings" / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "backend-2000-01-01.log").write_text("old\n", encoding="utf-8")
    (directory / "backend-2099-01-01.log").write_text(
        "".join(f"行 {index}\n" for index in range(30)), encoding="utf-8"
    )
    body = client.get("/api/v1/logs", params={"limit": 5}).json()
    assert body["file"] == "backend-2099-01-01.log"
    assert body["lines"] == [f"行 {index}\n" for index in range(25, 30)]
    assert Path(body["directory"]) == directory
    assert len(client.get("/api/v1/logs", params={"limit": 0}).json()["lines"]) == 1
