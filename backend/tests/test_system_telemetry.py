from __future__ import annotations

import subprocess
from types import SimpleNamespace

from app import system_metrics
from app.system_metrics import SystemTelemetrySampler


def test_system_telemetry_endpoint(client):
    response = client.get("/api/v1/system/telemetry")
    assert response.status_code == 200
    body = response.json()
    assert body["timestamp"] > 0
    assert body["uptime_seconds"] >= 0
    assert body["cpu"]["logical_cores"] >= 1
    assert body["cpu"]["physical_cores"] >= 1
    assert 0.0 <= body["cpu"]["percent"] <= 100.0
    assert len(body["cpu"]["per_core"]) == body["cpu"]["logical_cores"]
    assert body["memory"]["total_bytes"] > 0
    assert 0.0 <= body["memory"]["percent"] <= 100.0
    assert body["memory"]["app_rss_bytes"] > 0
    assert body["gpu_provider"] in {"nvml", "nvidia-smi", "none"}
    assert isinstance(body["gpus"], list)
    assert body["disk"]["total_bytes"] > 0

    unauthorized = client.get(
        "/api/v1/system/telemetry", headers={"Authorization": "Bearer invalid"}
    )
    assert unauthorized.status_code == 401


def test_sampler_nvml_device_metrics(monkeypatch):
    sampler = SystemTelemetrySampler()
    fake_gpu = {
        "index": 0,
        "name": "NVIDIA RTX 4090",
        "driver": "560.94",
        "utilization_percent": 72.0,
        "memory_utilization_percent": 48.0,
        "memory_used_bytes": 8 * 1024**3,
        "memory_total_bytes": 24 * 1024**3,
        "memory_percent": 33.3,
        "temperature_c": 66.0,
        "power_w": 245.5,
        "power_limit_w": 450.0,
        "clock_mhz": 2520,
        "memory_clock_mhz": 10501,
        "fan_percent": 55.0,
    }
    monkeypatch.setattr(sampler._nvml, "sample", lambda: [fake_gpu])
    snap = sampler.sample(cuda_available=True)
    assert snap["gpu_provider"] == "nvml"
    assert snap["cuda_available"] is True
    assert snap["gpus"] == [fake_gpu]
    sampler.close()


def test_sampler_nvidia_smi_fallback_and_na_fields(monkeypatch):
    sampler = SystemTelemetrySampler()
    sampler._smi_unavailable = False
    monkeypatch.setattr(sampler._nvml, "sample", lambda: None)

    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout="0, NVIDIA RTX A2000, 551.23, 45, 22, 2048, 8192, 58, 42.5, [N/A], 1450, 6000, [Not Supported]\n",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    snap = sampler.sample(cuda_available=False)
    assert snap["gpu_provider"] == "nvidia-smi"
    assert len(snap["gpus"]) == 1
    gpu = snap["gpus"][0]
    assert gpu["name"] == "NVIDIA RTX A2000"
    assert gpu["driver"] == "551.23"
    assert gpu["utilization_percent"] == 45.0
    assert gpu["memory_percent"] == 25.0
    assert gpu["power_w"] == 42.5
    assert gpu["power_limit_w"] is None
    assert gpu["fan_percent"] is None
    sampler.close()


def test_sampler_graceful_cpu_only(monkeypatch):
    sampler = SystemTelemetrySampler()
    sampler._smi_unavailable = False
    monkeypatch.setattr(sampler._nvml, "sample", lambda: None)

    def missing_smi(*_args, **_kwargs):
        raise FileNotFoundError("nvidia-smi not found")

    monkeypatch.setattr(subprocess, "run", missing_smi)
    snap = sampler.sample(cuda_available=False)
    assert snap["gpu_provider"] == "none"
    assert snap["gpus"] == []
    assert sampler._smi_unavailable is True
    assert system_metrics.cpu_model_name()
    sampler.close()
