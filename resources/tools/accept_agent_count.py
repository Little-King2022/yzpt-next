"""Real count-query regression with normal tools and unchanged configured budgets."""

from __future__ import annotations

import argparse
import json
import logging
import secrets
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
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
    parser.add_argument("--config-directory", required=True, type=Path)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--observation-id", required=True)
    parser.add_argument("--resume-run")
    args = parser.parse_args()
    source = args.workspace.resolve()
    output = (
        ROOT
        / "artifacts/agent-count"
        / (time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3))
    )
    output.mkdir(parents=True)
    target = output / "中文 计数复验"
    report = {"status": "started", "runs": [], "source": str(source)}
    logging.disable(logging.CRITICAL)
    from loguru import logger

    logger.remove()
    try:
        report["source_before"] = copy_metadata(source, target)
        if args.resume_run:
            # Preserve encrypted provider protocol state for the actual failed Run.
            from app.agent.protocol_context import context_path

            for legacy in (False, True):
                original_protocol = context_path(source, args.resume_run, legacy=legacy)
                if original_protocol.is_file():
                    target_protocol = context_path(target, args.resume_run, legacy=legacy)
                    target_protocol.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(original_protocol, target_protocol)
        with sqlite3.connect((target / "yzpt.db").as_uri() + "?mode=ro", uri=True) as db:
            counts = dict(
                db.execute("SELECT observation_id,COUNT(*) FROM plot GROUP BY observation_id")
            )
        report["expected_current"] = counts.get(args.observation_id, 0)
        report["expected_project"] = sum(counts.values())
        original = Settings(args.config_directory)
        config = ModelConfiguration(original).read()
        settings = MetadataSettings(
            original, target, config.max_requests, config.max_runtime_seconds
        )
        settings.write({"agent_read_only": False})
        ModelConfiguration(settings).install_snapshot(config)
        report["budget"] = {
            key: value for key, value in config.model_dump().items() if key.startswith("max_")
        }
        from fastapi.testclient import TestClient

        from app.api import create_app

        token = secrets.token_urlsafe(32)
        app = create_app(token, secrets.token_urlsafe(32), settings)
        with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
            baseline = {job["id"] for job in app.state.jobs.list()}
            conversation = None
            cases = [
                ("当前一共有多少个数字小区？", report["expected_current"]),
                ("整个项目一共有多少个数字小区？", report["expected_project"]),
            ]
            if args.resume_run:
                cases.append(("resume_failed_run", report["expected_current"]))
            for prompt, expected in cases:
                started = time.monotonic()
                if prompt == "resume_failed_run":
                    run = request_json(
                        client,
                        "POST",
                        f"/agent/runs/{args.resume_run}:continue",
                        {
                            "request_id": secrets.token_hex(16),
                        },
                    )
                else:
                    run = request_json(
                        client,
                        "POST",
                        "/agent/runs",
                        {
                            "request_id": secrets.token_hex(16),
                            "prompt": prompt,
                            "observation_id": args.observation_id,
                            "conversation_id": conversation,
                        },
                    )
                while True:
                    run = request_json(client, "GET", "/agent/runs/" + run["id"])
                    if run["status"] not in {"queued", "running", "waiting_job"}:
                        break
                    if time.monotonic() - started > config.max_runtime_seconds + 15:
                        raise RuntimeError("acceptance_deadline")
                    time.sleep(0.1)
                conversation = run["conversation_id"]
                stream = client.get(f"/api/v1/agent/runs/{run['id']}/stream").text
                (output / (run["id"] + ".sse")).write_text(stream, encoding="utf-8")
                chunks = stream_chunks(stream)
                answer = "".join(
                    item.get("delta", "") for item in chunks if item.get("type") == "text-delta"
                )
                calls = [
                    item["toolName"]
                    for item in chunks
                    if item.get("type") == "tool-input-available"
                ]
                report["runs"].append(
                    {
                        "run_id": run["id"],
                        "prompt": prompt,
                        "status": run["status"],
                        "usage": run["usage"],
                        "seconds": time.monotonic() - started,
                        "tools": calls,
                        "answer": answer,
                    }
                )
                assert run["status"] == "completed", "query_not_completed"
                assert str(expected) in answer, "answer_count_mismatch"
                assert "read_workspace_context" in calls, "fresh_count_evidence_missing"
                assert not set(calls).intersection(
                    {"list_files", "execute_native", "delegate_task", "propose_plot_changes"}
                ), "query_detoured"
                assert run["usage"]["requests"] <= 4 and run["usage"]["tool_calls"] <= 6, (
                    "excessive_query_work"
                )
            assert {job["id"] for job in app.state.jobs.list()} == baseline, "query_created_job"
            report["status"] = "passed"
    except Exception as error:
        report.update(
            status="failed",
            failure_type=type(error).__name__,
            failure_code=getattr(error, "code", None),
        )
        if isinstance(error, (AssertionError, RuntimeError)):
            report["failure_code"] = str(error)
    finally:
        report["source_unchanged"] = file_hash(source / "yzpt.db") == report.get("source_before")
        (output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps({"status": report["status"], "report": str(output / "report.json")}))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
