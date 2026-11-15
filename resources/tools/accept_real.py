"""Private acceptance on user-authorized legacy assets. Outputs stay ignored."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import psutil
import rasterio
from fastapi.testclient import TestClient
from shapely.geometry import shape

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.api import create_app
from app.core import Settings


def import_only() -> None:
    """Re-import the original GB raster in an isolated workspace, without inference."""
    records = json.loads((ROOT / "resources/cache/real-inputs.json").read_text("utf-8"))
    source = Path(next(row["path"] for row in records if row["bytes"] == 1_044_801_286))
    original_stat = source.stat()
    target = ROOT / "artifacts/real-acceptance/import-cache" / str(time.time_ns())
    target.mkdir(parents=True)
    report = {
        "input": str(source),
        "input_bytes": original_stat.st_size,
        "baseline_seconds": 16.37,
        "regression_limit_seconds": 16.37 * 1.25,
        "requested_cache_override": os.environ.get("YZPT_JOB_GDAL_CACHE"),
        "run_directory": str(target),
        "os_file_cache_cleared": False,
    }
    app = create_app("import-cache", "private", Settings(target / "settings"))
    with TestClient(app, headers={"Authorization": "Bearer import-cache"}) as client:

        def request(method, path, **kwargs):
            response = client.request(method, "/api/v1" + path, **kwargs)
            assert response.status_code == 200, response.text
            return response.json()

        workspace = target / "中文 多光谱导入复核"
        app.state.access.grant(str(workspace))
        request(
            "POST",
            "/workspace/create",
            json={
                "path": str(workspace),
                "name": "导入缓存复核",
                "region_code": "320682",
            },
        )
        experiment = request("POST", "/experiments", json={"name": "导入回归"})
        sensor = request("GET", "/sensors")[0]
        observation = request(
            "POST",
            "/observations",
            json={
                "experiment_id": experiment["id"],
                "name": "真实多光谱",
                "observed_at": "2026-11-15T00:00:00Z",
                "sensor_profile_id": sensor["id"],
            },
        )
        app.state.access.grant(str(source))
        start = time.perf_counter()
        submitted = request(
            "POST",
            "/datasets:import",
            json={"path": str(source), "observation_id": observation["id"]},
        )
        identifier = submitted["id"]
        process = None
        peak = 0
        samples = 0
        deadline = time.monotonic() + 1200
        while True:
            try:
                if process is None:
                    control = app.state.jobs.active.get(identifier)
                    worker = control.get("process") if control else None
                    if worker is not None and worker.pid:
                        process = psutil.Process(worker.pid)
                        report["worker_pid"] = worker.pid
                if process is not None:
                    memory = process.memory_info()
                    peak = max(peak, memory.rss, getattr(memory, "peak_wset", 0))
                    samples += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
                pass
            current = app.state.workspace.get("job", identifier)["data"]
            if (
                current["state"] in ("succeeded", "failed", "cancelled")
                and identifier not in app.state.jobs.active
            ):
                break
            if time.monotonic() > deadline:
                request("POST", f"/jobs/{identifier}:cancel")
                raise TimeoutError(identifier)
            time.sleep(0.02)
        duration = time.perf_counter() - start
        report.update(
            job_id=identifier,
            state=current["state"],
            wall_seconds=duration,
            worker_peak_working_set_bytes=peak,
            memory_samples=samples,
            slowdown_percent=(duration / 16.37 - 1) * 100,
            within_25_percent=duration <= 16.37 * 1.25,
            job=current,
        )
        report["runtime"] = current.get("runtime")
        report["worker_cache_mb"] = (current.get("runtime") or {}).get("gdal_cache_mb")
        if current["state"] == "succeeded":
            dataset = current["result"]["dataset"]
            output = workspace / dataset["path_rel"]
            with rasterio.open(output) as src:
                report["output"] = {
                    "bytes": output.stat().st_size,
                    "crs": src.crs.to_string(),
                    "width": src.width,
                    "height": src.height,
                    "count": src.count,
                    "image_structure": src.tags(ns="IMAGE_STRUCTURE"),
                    "overviews": src.overviews(1),
                }
                report["cog_valid"] = (
                    src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") == "COG"
                    and bool(src.overviews(1))
                    and src.count == 5
                )
        report["source_stat_unchanged"] = (
            original_stat.st_size,
            original_stat.st_mtime_ns,
        ) == (source.stat().st_size, source.stat().st_mtime_ns)
        request("POST", "/workspace/close")
    report["status"] = (
        "passed"
        if (
            report["state"] == "succeeded"
            and report.get("cog_valid")
            and report["source_stat_unchanged"]
            and report["within_25_percent"]
            and samples > 0
        )
        else "failed"
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (target / "report.json").write_text(text, "utf-8")
    (ROOT / "artifacts/real-acceptance/import-cache-report.json").write_text(
        text, "utf-8"
    )
    print(text, flush=True)
    if report["status"] != "passed":
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--import-only", action="store_true")
    if parser.parse_args().import_only:
        import_only()
        return
    records = json.loads((ROOT / "resources/cache/real-inputs.json").read_text("utf-8"))
    rgb = next(
        Path(row["path"]) for row in records if Path(row["path"]).stem == "wyl0716rbg"
    )
    large = next(Path(row["path"]) for row in records if row["bytes"] > 1_000_000_000)
    model = next((ROOT.parent / "CODE").rglob("jinchuanjing_plot/yolo11-seg_v1.onnx"))
    target = ROOT / "artifacts/real-acceptance"
    target.mkdir(parents=True, exist_ok=True)
    os.environ["YZPT_ORT_PROFILE"] = str(target / "profiles")
    report = {"inputs": {"rgb": str(rgb), "gb": str(large), "model": str(model)}}
    app = create_app("acceptance", "private", Settings(target / "settings"))
    with TestClient(app, headers={"Authorization": "Bearer acceptance"}) as client:

        def request(method, path, **kwargs):
            response = client.request(method, "/api/v1" + path, **kwargs)
            assert response.status_code == 200, response.text
            return response.json()

        workspace = target / "真实影像 验收项目"
        app.state.access.grant(str(workspace))
        if (workspace / "yzpt.db").exists():
            request("POST", "/workspace/open", json={"path": str(workspace)})
        else:
            request(
                "POST",
                "/workspace/create",
                json={
                    "path": str(workspace),
                    "name": "真实影像验收",
                    "region_code": "320682",
                },
            )
        exps = request("GET", "/experiments")
        exp = (
            exps[0]
            if exps
            else request("POST", "/experiments", json={"name": "旧版数据验证"})
        )
        sensors = request("GET", "/sensors")
        obs_list = request("GET", "/observations")
        obs = (
            obs_list[0]
            if obs_list
            else request(
                "POST",
                "/observations",
                json={
                    "experiment_id": exp["id"],
                    "name": "真实航拍",
                    "observed_at": "2026-11-10T00:00:00Z",
                    "sensor_profile_id": sensors[0]["id"],
                },
            )
        )
        report["workspace"] = str(workspace)
        report["observation_id"] = obs["id"]

        def wait(job, timeout=1200):
            start = time.perf_counter()
            previous = None
            while time.perf_counter() - start < timeout:
                item = next(
                    row for row in request("GET", "/jobs") if row["id"] == job["id"]
                )
                if item["message"] != previous:
                    print(item["type"], item["state"], item["message"], flush=True)
                    previous = item["message"]
                if (
                    item["state"] in ("succeeded", "failed", "cancelled")
                    and item["id"] not in app.state.jobs.active
                ):
                    assert item["state"] == "succeeded", item
                    return item, time.perf_counter() - start
                time.sleep(0.2)
            raise TimeoutError(job)

        datasets = request("GET", "/datasets", params={"observation_id": obs["id"]})
        report["imports"] = []
        for path in [rgb, large]:
            existing = next((row for row in datasets if row["name"] == path.stem), None)
            if existing:
                dataset, seconds = existing, None
            else:
                app.state.access.grant(str(path))
                job, seconds = wait(
                    request(
                        "POST",
                        "/datasets:import",
                        json={"path": str(path), "observation_id": obs["id"]},
                    )
                )
                dataset = job["result"]["dataset"]
            report["imports"].append(
                {
                    "name": path.stem,
                    "bytes": path.stat().st_size,
                    "seconds": seconds,
                    "dataset_id": dataset["id"],
                }
            )
            if path == rgb:
                rgb_dataset = dataset
        app.state.access.grant(str(model))
        with model.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        base = {
            "dataset_id": rgb_dataset["id"],
            "model_path": str(model),
            "model_sha256": digest,
            "model_source": "User-authorized legacy local model; ownership/license unverified",
            "model_license": "LicenseRef-Private-Evaluation",
            "mode": "overview",
            "confidence": 0.45,
            "iou": 0.25,
        }
        predictions = {}
        report["annotation"] = {}
        for device in ["cuda:0", "cpu"]:
            job, seconds = wait(
                request("POST", "/plots:auto-label", json=base | {"device": device})
            )
            result = job["result"]
            predictions[device] = result["pending"]
            features = result["pending"]["features"]
            assert features and all(
                shape(feature["geometry"]).is_valid for feature in features
            )
            report["annotation"][device] = {
                "seconds": seconds,
                "count": len(features),
                "device": result["device"],
                "model": result["model"],
            }
            (target / f"predictions-{device.replace(':', '-')}.geojson").write_text(
                json.dumps(result["pending"]), "utf-8"
            )
        gpu = [
            shape(feature["geometry"]) for feature in predictions["cuda:0"]["features"]
        ]
        cpu = [shape(feature["geometry"]) for feature in predictions["cpu"]["features"]]
        ious = [max(a.intersection(b).area / a.union(b).area for b in cpu) for a in gpu]
        report["agreement"] = {
            "matched_iou_min": min(ious),
            "matched_iou_median": float(np.median(ious)),
            "matched_iou_mean": float(np.mean(ious)),
            "count_equal": len(gpu) == len(cpu),
            "human_ground_truth": False,
        }
        fields = request("GET", "/fields", params={"observation_id": obs["id"]})
        field = (
            fields[0]
            if fields
            else request(
                "POST",
                "/fields",
                json={
                    "observation_id": obs["id"],
                    "name": "自动标注田块",
                    "crs": predictions["cuda:0"]["crs"],
                },
            )
        )
        collection = request("GET", "/plots", params={"observation_id": obs["id"]})
        saved = request(
            "POST",
            "/plots:batch",
            json=predictions["cuda:0"]
            | {
                "revision": collection["revision"],
                "observation_id": obs["id"],
                "field_id": field["id"],
                "ignore_overlaps": True,
            },
        )
        codes = [feature["properties"]["plot_code"] for feature in saved["features"]]
        assert len(set(codes)) == len(gpu)
        export = target / ("真实标注-" + str(time.time_ns()) + ".gpkg")
        app.state.access.grant(str(export))
        wait(
            request(
                "POST",
                "/plots:export",
                json={
                    "path": str(export),
                    "observation_id": obs["id"],
                    "format": "GPKG",
                },
            )
        )
        request("POST", "/workspace/close")
        request("POST", "/workspace/open", json={"path": str(workspace)})
        reopened = request("GET", "/plots", params={"observation_id": obs["id"]})
        assert all(
            saved[key] == reopened[key] for key in ["features", "crs", "revision"]
        )
        report["persistence"] = {
            "count": len(codes),
            "codes_unique": True,
            "reopen_exact": True,
            "export_bytes": export.stat().st_size,
            "warnings": saved["warnings"],
        }
        report["gpu"] = client.get("/health").json()["gpu"]
    (target / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
