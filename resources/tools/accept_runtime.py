# SPDX-License-Identifier: AGPL-3.0-only
"""Real-model GPU cancellation and tile response measurements on private acceptance workspace."""

import json
import math
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.api import create_app
from app.core import Settings


def memory():
    result = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return int(result.stdout.splitlines()[0])


def main():
    target = ROOT / "artifacts/real-acceptance"
    report = json.loads((target / "report.json").read_text("utf-8"))
    app = create_app("runtime", "private", Settings(target / "runtime-settings"))
    with TestClient(app, headers={"Authorization": "Bearer runtime"}) as client:
        app.state.access.grant(report["workspace"])
        response = client.post(
            "/api/v1/workspace/open", json={"path": report["workspace"]}
        )
        assert response.status_code == 200
        imports = [
            job
            for job in client.get("/api/v1/jobs").json()
            if job["type"] == "import" and job["state"] == "succeeded"
        ]
        report["imports_original"] = [
            {
                "bytes": Path(job["params"]["path"]).stat().st_size,
                "seconds": (
                    datetime.fromisoformat(job["finished_at"])
                    - datetime.fromisoformat(job["created_at"])
                ).total_seconds(),
            }
            for job in imports
        ]
        datasets = client.get(
            "/api/v1/datasets", params={"observation_id": report["observation_id"]}
        ).json()
        gb = next(row for row in datasets if row["name"] == "20220307_DGB_RG_30")
        west, south, east, north = gb["data"]["bbox"]
        lat, lon = (south + north) / 2, (west + east) / 2
        latencies = []
        for z in [16, 17, 18, 19, 20] * 4:
            n = 2**z
            x = int((lon + 180) / 360 * n)
            y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
            started = time.perf_counter()
            response = client.get(
                f"/api/v1/tiles/{gb['id']}/{z}/{x}/{y}.png", params={"bands": "1,2,3"}
            )
            assert response.status_code == 200
            latencies.append((time.perf_counter() - started) * 1000)
        report["tiles"] = {
            "samples": len(latencies),
            "p50_ms": float(np.median(latencies)),
            "p95_ms": float(np.percentile(latencies, 95)),
            "max_ms": max(latencies),
        }
        rgb = next(row for row in datasets if row["name"] == "wyl0716rbg")
        app.state.access.grant(report["inputs"]["model"])
        before = memory()
        params = {
            "dataset_id": rgb["id"],
            "model_path": report["inputs"]["model"],
            "model_sha256": report["annotation"]["cuda:0"]["model"]["sha256"],
            "model_source": "User-authorized legacy local model",
            "model_license": "LicenseRef-Private-Evaluation",
            "device": "cuda:0",
            "mode": "tiled",
            "tile_size": 1024,
        }
        response = client.post("/api/v1/plots:auto-label", json=params)
        assert response.status_code == 200, response.text
        identifier = response.json()["id"]
        deadline = time.monotonic() + 90
        peak = before
        process = None
        while time.monotonic() < deadline:
            current = next(
                row
                for row in client.get("/api/v1/jobs").json()
                if row["id"] == identifier
            )
            peak = max(peak, memory())
            control = app.state.jobs.active.get(identifier)
            process = control["process"] if control else process
            if current["progress"] > 0.05:
                break
            assert current["state"] not in ["failed", "succeeded"]
            time.sleep(0.2)
        assert process is not None and current["progress"] > 0.05
        worker_pid = process.pid
        started = time.perf_counter()
        response = client.post(f"/api/v1/jobs/{identifier}:cancel")
        assert response.status_code == 200
        while identifier in app.state.jobs.active and time.monotonic() < deadline:
            time.sleep(0.1)
        tasks = subprocess.run(
            ["tasklist", "/FI", f"PID eq {worker_pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert f'"{worker_pid}"' not in tasks.stdout
        duration = time.perf_counter() - started
        time.sleep(2)
        after = memory()
        current = next(
            row for row in client.get("/api/v1/jobs").json() if row["id"] == identifier
        )
        assert current["state"] == "cancelled" and current["result"] is None
        report["cancellation"] = {
            "seconds": duration,
            "worker_pid": worker_pid,
            "worker_exited": True,
            "state": current["state"],
            "no_partial_results": True,
            "gpu_memory_before_mb": before,
            "gpu_memory_peak_mb": peak,
            "gpu_memory_after_mb": after,
            "measurement_scope": "whole GPU (WDDM); desktop processes may vary",
            "returned_within_256mb": after <= before + 256,
        }
        assert report["cancellation"]["returned_within_256mb"]
    (target / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
    )
    print(
        json.dumps(
            {key: report[key] for key in ["imports_original", "tiles", "cancellation"]},
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
