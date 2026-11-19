"""Opt-in, small real-data acceptance in a metadata clone with read-only source use."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core import Settings


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--plots", type=int, default=6)
    parser.add_argument("--live-model", action="store_true")
    parser.add_argument("--config-directory", type=Path,
                        default=Path(os.environ.get("APPDATA", "")) / "YZPT")
    args = parser.parse_args()
    source = args.workspace.resolve()
    output = ROOT / "artifacts/phenotyping" / (time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3))
    output.mkdir(parents=True)
    # Input hard links require the same volume; keep the isolated clone in local temp on C:.
    target = Path(tempfile.mkdtemp(prefix="yzpt-phenotype-")) / "盐城小麦 验收副本"
    target.mkdir(parents=True)
    report = {"source": str(source), "workspace_copy": str(target), "checks": []}
    before = digest(source / "yzpt.db")
    with (
        sqlite3.connect(f"file:{(source / 'yzpt.db').as_posix()}?mode=ro", uri=True) as origin,
        sqlite3.connect(target / "yzpt.db") as destination,
    ):
        origin.backup(destination)
    config_directory = tempfile.TemporaryDirectory(prefix="yzpt-phenotyping-settings-")
    settings = Settings(Path(config_directory.name))
    settings.write({"last_workspace": str(target), "theme": "light"})
    from app.api import create_app
    from fastapi.testclient import TestClient

    token = secrets.token_urlsafe(32)
    app = create_app(token, secrets.token_urlsafe(32), settings)

    def request(client, method, path, **options):
        response = getattr(client, method)("/api/v1" + path, **options)
        if response.status_code >= 400:
            raise RuntimeError(f"{path}: {response.status_code} {response.text[:500]}")
        return response.json()

    def wait_job(client, job):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            current = next(item for item in request(client, "get", "/jobs") if item["id"] == job["id"])
            if current["state"] in {"succeeded", "failed", "cancelled"}:
                if current["state"] != "succeeded":
                    raise RuntimeError(json.dumps(current, ensure_ascii=False)[:1500])
                return current
            time.sleep(0.2)
        raise RuntimeError("acceptance_job_timeout")

    try:
        with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
            ws = app.state.workspace
            report["project"] = ws.list("project")[0]["name"]
            # Hard links avoid copying GB inputs. New outputs use new filenames in this clone.
            for dataset in ws.list("dataset"):
                if dataset["data"].get("kind") != "raster":
                    continue
                relative = dataset["data"]["path_rel"]
                origin, destination = (source / relative).resolve(), (target / relative).resolve()
                if not origin.is_relative_to(source) or not destination.is_relative_to(target):
                    raise RuntimeError("dataset_path_outside_workspace")
                if origin.is_file():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.hardlink_to(origin)
            observations = []
            for observation in sorted(ws.list("observation"), key=lambda row: row["data"]["observed_at"]):
                collection = app.state.agent_runtime.plots.collection(observation["id"])
                raster = next((row for row in ws.list("dataset", observation["id"])
                               if row["data"].get("kind") == "raster"
                               and row["data"].get("meta", {}).get("data_role") not in {"dsm", "dtm", "plot_mask"}
                               and len(row["data"].get("meta", {}).get("bands", [])) >= 3), None)
                if raster and collection["features"]:
                    observations.append((observation, raster, collection))
            if not observations:
                raise RuntimeError("no_saved_rgb_plots")
            experiment = observations[0][0]["parent_id"]
            observations = [row for row in observations if row[0]["parent_id"] == experiment][:2]
            selected_codes = {row["properties"]["plot_code"] for row in observations[0][2]["features"][:args.plots]}
            measured = []
            for observation, raster, collection in observations:
                feature_ids = [str(row["id"]) for row in collection["features"]
                               if row["properties"]["plot_code"] in selected_codes]
                if not feature_ids:
                    feature_ids = [str(row["id"]) for row in collection["features"][:args.plots]]
                body = {"observation_id": observation["id"], "dataset_id": raster["id"],
                        "algorithms": ["coverage", "exg", "vari"], "plot_ids": feature_ids}
                original_signature = (source / raster["data"]["path_rel"]).stat()
                job = wait_job(client, request(client, "post", "/phenotyping/measurements", json=body))
                rows = request(client, "get", "/phenotyping/measurements",
                               params={"observation_id": observation["id"]})
                assert len(rows) == len(feature_ids) * 3 and any(row["value"] is not None for row in rows)
                assert (source / raster["data"]["path_rel"]).stat().st_mtime_ns == original_signature.st_mtime_ns
                measured.append({"observation_id": observation["id"], "dataset_id": raster["id"],
                                 "job_id": job["id"], "rows": rows, "plot_ids": feature_ids})
                print(json.dumps({"measurement": job["id"], "rows": len(rows)}, ensure_ascii=False), flush=True)
            report["measurements"] = measured
            recipe = request(client, "post", "/phenotyping/recipes", json={"job_id": measured[0]["job_id"], "name": "盐城小麦 RGB 表型方法"})
            report["recipe_id"] = recipe["id"]
            analysis_ids = []
            observation_ids = [row["observation_id"] for row in measured]
            specs = [
                {"kind": "correlation", "traits": ["coverage", "exg", "vari"], "method": "spearman"},
                {"kind": "regression", "target": "coverage", "predictors": ["exg"], "method": "linear"},
                {"kind": "trend", "traits": ["exg"]},
                {"kind": "distribution", "traits": ["coverage"], "group_by": "variety"},
                {"kind": "screen", "filters": [{"trait": "coverage", "minimum": 0, "maximum": 100}]},
                {"kind": "geodetector", "target": "coverage", "predictors": ["exg"], "strata_bins": 2},
            ]
            for spec in specs:
                job = wait_job(client, request(client, "post", "/analysis", json={"observation_ids": observation_ids, **spec}))
                analysis_ids.append(job["result"]["analysis_id"])
            report["analysis_ids"] = analysis_ids
            job = wait_job(client, request(client, "post", "/reports", json={"analysis_ids": analysis_ids, "title": "2025盐城小麦实验表型分析报告"}))
            report["report"] = request(client, "get", "/reports/" + job["result"]["report_id"])
            report["checks"].extend(["real_rgb_pixels", "measurement_publication", "recipe", "six_analysis_kinds", "docx_report"])
            if args.live_model:
                from app.agent.config import ModelConfiguration

                original = Settings(args.config_directory)
                config = ModelConfiguration(original)
                ModelConfiguration(settings).install_snapshot(config.read().model_copy(update={
                    "max_requests": 20, "max_tool_calls": 50, "max_runtime_seconds": 240,
                }), original)
                runtime = app.state.agent_runtime
                run = request(client, "post", "/agent/runs", json={
                    "request_id": "phenotype-" + secrets.token_hex(10),
                    "observation_id": measured[0]["observation_id"],
                    "prompt": "核对当前观测已有的覆盖度、ExG和VARI真实测量与QC，读取表型分析技能，使用现有工具对该观测做一次Pearson覆盖度与ExG相关分析，等待实际Job完成后读取分析结果。最后用中文报告r、p、n及Job/分析证据ID，说明只是探索性相关。不要重新测量影像或编写脚本。",
                })
                deadline = time.monotonic() + 270
                while time.monotonic() < deadline:
                    current = request(client, "get", "/agent/runs/" + run["id"])
                    if current["status"] not in {"queued", "running", "waiting_job"}:
                        report["live_model"] = current
                        break
                    time.sleep(0.4)
                else:
                    raise RuntimeError("live_model_timeout")
                if current["status"] != "completed":
                    raise RuntimeError("live_model_failed:" + str(current.get("message")))
                owned = [row for row in runtime.jobs.list() if row.get("owner_run_id") == run["id"]]
                assert any(row["type"] == "analysis" and row["state"] == "succeeded" for row in owned)
                report["checks"].append("real_model_tool_analysis")
        report["source_db_unchanged"] = digest(source / "yzpt.db") == before
        assert report["source_db_unchanged"]
        report["status"] = "passed"
    except Exception as error:
        report["status"], report["error"] = "failed", str(error)
        raise
    finally:
        config_directory.cleanup()
        (output / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(str(output / "acceptance.json"), flush=True)


if __name__ == "__main__":
    main()
