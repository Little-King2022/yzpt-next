"""Opt-in real model acceptance against full, isolated raster copies."""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "resources/tools"))
from accept_agent_model import (  # noqa: E402
    MetadataSettings,
    copy_metadata,
    file_hash,
    request_json,
    stream_chunks,
)

from app.agent.config import ModelConfiguration  # noqa: E402
from app.core import Settings  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-directory", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--resume-workspace", type=Path)
    parser.add_argument("--resume-run")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    output = (
        ROOT
        / "artifacts/agent-compute"
        / (time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3))
    )
    output.mkdir(parents=True)
    target = (
        args.resume_workspace.resolve() if args.resume_workspace else output / "中文 自主处理项目"
    )
    if args.resume_workspace and (
        not args.resume_run or not target.is_relative_to((ROOT / "artifacts").resolve())
    ):
        parser.error("resume requires a run and an isolated workspace under artifacts")
    source = args.workspace.resolve()
    report = {
        "status": "started",
        "output": str(output),
        "source": str(source),
        "source_hashes": {},
        "verify_only": args.verify_only,
    }
    logging.disable(logging.CRITICAL)
    from loguru import logger

    logger.remove()
    original = Settings(args.config_directory)
    try:
        report["source_db_before"] = (
            file_hash(source / "yzpt.db")
            if args.resume_workspace
            else copy_metadata(source, target)
        )
        report["workspace_copy"] = str(target)
        settings = MetadataSettings(original, target, 8, 180)
        settings.write(
            {
                "agent_read_only": False,
                "agent_model": ModelConfiguration(original)
                .read()
                .model_copy(
                    update={
                        "max_requests": 14,
                        "max_tool_calls": 40,
                        "max_runtime_seconds": 300,
                    }
                )
                .model_dump(mode="json"),
            }
        )
        from fastapi.testclient import TestClient

        from app.api import create_app

        token = secrets.token_urlsafe(32)
        app = create_app(token, secrets.token_urlsafe(32), settings)
        with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
            runtime = app.state.agent_runtime
            for item in runtime.ws.list("dataset"):
                relative = item["data"].get("path_rel")
                if item["data"].get("kind") != "raster" or not relative:
                    continue
                origin = (source / relative).resolve()
                destination = (target / relative).resolve()
                if not origin.is_relative_to(source) or not destination.is_relative_to(target):
                    raise RuntimeError("dataset_path_outside_workspace")
                if args.resume_workspace and not origin.is_file():
                    continue
                digest = file_hash(origin)
                report["source_hashes"][relative] = digest
                destination.parent.mkdir(parents=True, exist_ok=True)
                if not args.resume_workspace:
                    shutil.copy2(origin, destination)
                assert file_hash(destination) == digest
            observation = runtime.ws.list("observation")[0]
            datasets = runtime.ws.list("dataset", observation["id"])
            selected = next(item for item in datasets if item["data"].get("kind") == "raster")
            predecessors = []
            prior_id = args.resume_run
            while prior_id:
                predecessors.append(prior_id)
                prior_id = runtime.repository.get_run(prior_id).get("predecessor_run_id")
            baseline = {
                job["id"]
                for job in runtime.jobs.list()
                if job.get("owner_run_id") not in predecessors
            }
            body = {
                "request_id": "compute-" + secrets.token_hex(12),
                "observation_id": observation["id"],
                "prompt": (
                    f"为当前观测的影像“{selected['name']}”（数据集ID {selected['id']}）生成快速浏览副本。"
                    "通过已有预处理能力选择合适的参数，保持原坐标系、全部波段及数据类型，最近邻重采样，"
                    "最长边不超过1024像元且至少900像元；这是新派生产物，不覆盖原图，不修改小区。"
                    "不要把经纬度的度数当作米。等待实际作业完成后，自主编写并执行一段原生Python辅助脚本，"
                    "用rasterio重新打开实际产物核对尺寸、波段、CRS、类型和nodata，打印含中文的JSON核验摘要。"
                    "只需读取头信息，无需额外逐像元计算。执行过程保留脚本和日志。"
                    f"本次隔离副本工作区绝对路径是 {target}。所有写入只在此工作区，禁止访问或修改源项目。"
                    "最后以实际Job、数据集和命令输出为证据回答。不要以计划或文字宣称代替执行。"
                ),
            }
            started = time.monotonic()
            route = f"/agent/runs/{args.resume_run}:continue" if args.resume_run else "/agent/runs"
            submit_body = (
                {
                    "request_id": body["request_id"],
                    "budget": {
                        "max_tokens": 300000,
                        "max_requests": 12,
                        "max_tool_calls": 30,
                        "max_runtime_seconds": 300,
                    },
                }
                if args.resume_run
                else body
            )
            if args.verify_only:
                if not args.resume_run:
                    raise RuntimeError("verification_requires_completed_run")
                run = request_json(client, "GET", "/agent/runs/" + args.resume_run)
            else:
                run = request_json(client, "POST", route, submit_body)
            report["run_id"] = run["id"]
            while True:
                run = request_json(client, "GET", "/agent/runs/" + run["id"])
                if run["status"] not in {"queued", "running", "waiting_job"}:
                    break
                if time.monotonic() - started > 320:
                    request_json(
                        client,
                        "POST",
                        f"/agent/runs/{run['id']}:cancel",
                        {"request_id": "timeout-" + run["id"]},
                    )
                    raise RuntimeError("acceptance_deadline")
                time.sleep(0.2)
            report.update(run=run, seconds=time.monotonic() - started)
            response = client.get(f"/api/v1/agent/runs/{run['id']}/stream")
            chunks = stream_chunks(response.text)
            (output / "public-stream.sse").write_text(response.text, encoding="utf-8")
            for prior_id in predecessors:
                if prior_id == run["id"]:
                    continue
                prior = client.get(f"/api/v1/agent/runs/{prior_id}/stream")
                chunks = stream_chunks(prior.text) + chunks
            calls = [chunk for chunk in chunks if chunk.get("type") == "tool-input-available"]
            report["calls"] = calls
            report["answer"] = "".join(
                chunk.get("delta", "") for chunk in chunks if chunk.get("type") == "text-delta"
            )
            jobs = [job for job in runtime.jobs.list() if job["id"] not in baseline]
            report["jobs"] = jobs
            report["artifacts"] = [
                item["data"]
                for item in runtime.ws.list("artifact")
                if item["data"].get("run_id") == run["id"]
            ]
            assert run["status"] == "completed", run.get("error_code") or "incomplete_run"
            derived = [
                job for job in jobs if job["type"] == "preprocess" and job["state"] == "succeeded"
            ]
            assert len(derived) == 1, "expected_single_preprocessing_job"
            job = derived[0]
            result = job.get("result") or {}
            identifiers = result.get("dataset_ids") or [result.get("dataset_id")]
            dataset = runtime.ws.get("dataset", identifiers[0])
            import numpy as np
            import rasterio
            from rasterio.warp import Resampling, reproject

            with (
                rasterio.open(target / selected["data"]["path_rel"]) as src,
                rasterio.open(target / dataset["data"]["path_rel"]) as dst,
            ):
                assert src.crs == dst.crs and src.count == dst.count and src.dtypes == dst.dtypes
                assert src.nodata == dst.nodata
                assert 900 <= max(dst.width, dst.height) <= 1024
                assert job["params"]["resampling"] == "nearest"
                expected = np.zeros((dst.count, dst.height, dst.width), dtype=dst.dtypes[0])
                from rasterio.enums import ColorInterp

                source_alpha = (
                    src.colorinterp.index(ColorInterp.alpha) + 1
                    if ColorInterp.alpha in src.colorinterp
                    else 0
                )
                reproject(
                    rasterio.band(src, list(src.indexes)),
                    expected,
                    dst_transform=dst.transform,
                    dst_crs=dst.crs,
                    src_nodata=src.nodata,
                    dst_nodata=dst.nodata,
                    src_alpha=source_alpha,
                    resampling=Resampling.nearest,
                    warp_mem_limit=64,
                )
                actual = dst.read()
                fraction = float(np.mean(actual == expected))
                report["raster_check"] = {
                    "width": dst.width,
                    "height": dst.height,
                    "count": dst.count,
                    "crs": str(dst.crs),
                    "dtype": dst.dtypes[0],
                    "nodata": dst.nodata,
                    "full_resolution_reference_equal_fraction": fraction,
                    "source_alpha_band": source_alpha,
                    "output_sha256": file_hash(Path(dst.name)),
                }
                assert fraction == 1.0, "raster_reference_mismatch"
            native = [
                chunk["output"]
                for chunk in chunks
                if chunk.get("type") == "tool-output-available"
                and isinstance(chunk.get("output"), dict)
                and "execution" in chunk["output"]
            ]
            assert any(item["execution"]["state"] == "succeeded" for item in native), (
                "native_execution_missing"
            )
            report["native"] = native
            for item in native:
                execution = item["execution"]
                if execution["state"] == "succeeded":
                    assert execution["exit_code"] == 0
                    assert not execution["stdout"]["decoding_errors"]
            events_before = runtime.repository.list_events(run["id"], limit=10000)
            if not args.verify_only:
                repeated = request_json(client, "POST", route, submit_body)
                assert repeated["id"] == run["id"]
            else:
                assert client.get(f"/api/v1/agent/runs/{run['id']}/stream").text == response.text
            assert events_before == runtime.repository.list_events(run["id"], limit=10000)
            assert {job["id"] for job in runtime.jobs.list()} == baseline | {
                job["id"] for job in jobs
            }
            report.update(
                status="passed", replay_created_no_job=True, verification_only=args.verify_only
            )
    except Exception as error:
        report.update(status="failed", failure_type=type(error).__name__)
        if isinstance(error, (AssertionError, RuntimeError)):
            report["failure_code"] = str(error)
    finally:
        report["source_db_unchanged"] = file_hash(source / "yzpt.db") == report.get(
            "source_db_before"
        )
        report["source_rasters_unchanged"] = all(
            file_hash(source / rel) == digest for rel, digest in report["source_hashes"].items()
        )
        if not report["source_db_unchanged"] or not report["source_rasters_unchanged"]:
            report["status"] = "failed"
        (output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        print(
            json.dumps(
                {"status": report["status"], "report": str(output / "report.json")},
                ensure_ascii=False,
            )
        )
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
    raise SystemExit(main())
