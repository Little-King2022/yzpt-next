"""Small, opt-in real-data acceptance of migrated models and point-cloud Jobs."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-workspace", type=Path, required=True)
    parser.add_argument("--pointcloud", type=Path, required=True)
    parser.add_argument("--live-model", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.INFO)
    from loguru import logger

    logger.remove()
    from app.api import create_app
    from app.core import Settings
    from fastapi.testclient import TestClient

    output = ROOT / "artifacts/science-extensions" / (time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3))
    output.mkdir(parents=True)
    base = args.base_workspace.resolve()
    target = Path(tempfile.mkdtemp(prefix="yzpt-science-")) / "真实数据 联合验收"
    target.mkdir()
    before = file_hash(base / "yzpt.db")
    with (
        sqlite3.connect(f"file:{(base / 'yzpt.db').as_posix()}?mode=ro", uri=True) as origin,
        sqlite3.connect(target / "yzpt.db") as destination,
    ):
        origin.backup(destination)
    for directory in ("rasters", "pointclouds", "tables", "vectors", "results", "reports", "thumbnails"):
        for source in (base / directory).rglob("*"):
            if source.is_file():
                destination = target / source.relative_to(base)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if source.drive.lower() == destination.drive.lower():
                    destination.hardlink_to(source)
                else:
                    shutil.copyfile(source, destination)
    config_directory = tempfile.TemporaryDirectory(prefix="yzpt-science-settings-")
    settings = Settings(Path(config_directory.name))
    settings.write({"last_workspace": str(target), "theme": "light"})
    token = secrets.token_urlsafe(32)
    app = create_app(token, secrets.token_urlsafe(32), settings)
    report = {"workspace": str(target), "settings": str(settings.path), "checks": []}

    def request(client, method, route, **options):
        response = getattr(client, method)("/api/v1" + route, **options)
        if response.status_code >= 400:
            raise RuntimeError(f"{route}: {response.status_code}: {response.text[:500]}")
        return response.json()

    def wait_job(client, job):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            current = app.state.workspace.get("job", job["id"])["data"]
            if current["state"] in {"succeeded", "failed", "cancelled"}:
                if current["state"] != "succeeded":
                    raise RuntimeError(f"{current['type']}: {current['message']}: {current.get('error_code')}")
                if job["id"] not in app.state.jobs.active:
                    return current
            time.sleep(0.15)
        raise RuntimeError("Job timeout")

    try:
        with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
            ws = app.state.workspace
            observation = min(ws.list("observation"), key=lambda row: row["data"]["observed_at"])
            observation_id = observation["id"]
            raster = next(row for row in ws.list("dataset", observation_id)
                          if row["data"].get("kind") == "raster"
                          and row["data"].get("role") == "source"
                          and {"red", "green", "blue"} <= {band.get("role") for band in row["data"].get("meta", {}).get("bands", [])})
            plot = app.state.agent_runtime.plots.collection(observation_id)["features"][0]
            report |= {"observation_id": observation_id, "rgb_id": raster["id"], "plot_id": str(plot["id"])}
            catalog = request(client, "get", "/phenotyping/legacy-models")
            assert len(catalog) == 6 and all(row["available"] for row in catalog)
            jobs = []
            for entry in catalog:
                body = {"observation_id": observation_id, "dataset_id": raster["id"],
                        "algorithm": entry["id"], "plot_ids": [str(plot["id"])]}
                headers = {"Idempotency-Key": "science-accept:" + entry["id"]}
                accepted = request(client, "post", "/phenotyping/legacy-models:run", json=body, headers=headers)
                assert request(client, "post", "/phenotyping/legacy-models:run", json=body, headers=headers)["id"] == accepted["id"]
                done = wait_job(client, accepted)
                assert done["publication_state"] == "published" and done["result"]["artifact_ids"]
                row = next(row for row in request(client, "get", "/phenotyping/measurements",
                    params={"observation_id": observation_id}) if row["job_id"] == done["id"])
                if entry["output_kind"] == "classification":
                    assert row["value"] is None and row["value_text"]
                    assert abs(sum(value["probability"] for value in row["class_probabilities"]) - 1) < 0.001
                else:
                    assert row["value"] is not None and row["value"] >= 0
                jobs.append({"algorithm": entry["id"], "job_id": done["id"], "value": row["value"],
                             "value_text": row["value_text"], "qc": row["qc"], "artifacts": done["result"]["artifact_ids"]})
                print(json.dumps(jobs[-1], ensure_ascii=False), flush=True)
            report["legacy_jobs"] = jobs
            report["checks"].append("six_real_legacy_operations_api_jobs_publication")
            app.state.access.grant(str(args.pointcloud.resolve()))
            imported = wait_job(client, request(client, "post", "/datasets:import", json={
                "observation_id": observation_id, "path": str(args.pointcloud.resolve()), "kind": "pointcloud",
            }))
            cloud_id = imported["result"]["dataset_id"] if imported["result"].get("dataset_id") else imported["result"]["dataset_ids"][0]
            metadata = request(client, "get", "/pointcloud/inputs/" + cloud_id)
            assert metadata["point_count"] > 0 and metadata["coordinate_unit"] == "m"
            body = {"observation_id": observation_id, "dataset_id": cloud_id, "coordinate_unit": "m",
                    "unit_source": "LAS EPSG:32651 horizontal linear meter; Pix4D output; absolute height datum unverified",
                    "target_points": 10000, "voxel_size_mm": 3, "contraction_iterations": 10}
            cloud_job = wait_job(client, request(client, "post", "/pointcloud/traits", json=body))
            cloud = request(client, "get", "/pointcloud/traits/" + cloud_job["result"]["pointcloud_result_id"])
            assert cloud["leaf_count"] > 0 and cloud["average_length_arc_mm"] > 0 and cloud["files"]
            report["pointcloud"] = {"dataset_id": cloud_id, "job_id": cloud_job["id"], "result": cloud}
            report["checks"].append("real_field_pointcloud_import_inspection_job_result")
            regressions = request(client, "get", "/raster-regressions")
            assert regressions and all(row["validation_metrics"] for row in regressions)
            for row in regressions:
                assert row["dataset_id"] and row["prediction_pixel_count"] > 0
            report["regression_ids"] = [row["id"] for row in regressions]
            report["checks"].append("read_actual_grouped_validation_and_prediction_records")
            if args.live_model:
                from app.agent.config import ModelConfiguration

                original = Settings(Path(os.environ["APPDATA"]) / "YZPT")
                config = ModelConfiguration(original)
                ModelConfiguration(settings).install_snapshot(config.read().model_copy(update={
                    "max_requests": 24, "max_tool_calls": 60, "max_runtime_seconds": 240,
                }), original)
                runtime = app.state.agent_runtime
                run = request(client, "post", "/agent/runs", json={
                    "request_id": "science-extra-" + secrets.token_hex(10), "observation_id": observation_id,
                    "prompt": (
                        "验证新科学工具：先读取migrated-models和raster-regression科学Skill，加载science_extensions。"
                        f"用真实RGB数据集{raster['id']}对小区{plot['id']}运行phenology_stage三分类，"
                        "等待真实Job结束并读取测量的value_text/概率/QC，不得使用脚本或旧结果代替此次新Job。"
                        f"随后读取实际栅格回归结果{regressions[0]['id']}的训练/验证指标和证据，"
                        "最后中文说明真实模型类别、证据ID、验证R²及不能据此宣称农业精度。不要重新做整景回归。"
                    ),
                })
                deadline = time.monotonic() + 270
                while time.monotonic() < deadline:
                    current = runtime.repository.get_run(run["id"])
                    if current["status"] not in {"queued", "running", "waiting_job"}:
                        break
                    time.sleep(0.3)
                if current["status"] != "completed":
                    raise RuntimeError("Real model run did not complete: " + str(current.get("message")))
                owned = [row for row in runtime.jobs.list() if row.get("owner_run_id") == run["id"]]
                assert any(row["type"] == "legacy_models" and row["state"] == "succeeded" for row in owned)
                report["agent"] = {"run_id": run["id"], "status": current["status"], "owned_jobs": [row["id"] for row in owned]}
                report["checks"].append("real_minimax_scientific_tools_and_model_job")
        report["base_database_unchanged"] = file_hash(base / "yzpt.db") == before
        assert report["base_database_unchanged"]
        report["status"] = "passed"
    except Exception as error:
        report |= {"status": "failed", "error": str(error)}
        raise
    finally:
        config_directory.cleanup()
        (output / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(output / "acceptance.json", flush=True)


if __name__ == "__main__":
    main()
