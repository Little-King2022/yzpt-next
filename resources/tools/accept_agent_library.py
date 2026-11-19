"""Real configured-model checks for fresh project facts, without hard-coded model responses."""

from __future__ import annotations

import argparse
import json
import logging
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from accept_agent_context import domain_hash  # noqa: E402
from accept_agent_model import MetadataSettings, copy_metadata, request_json, stream_chunks  # noqa: E402

from app.agent.config import ModelConfiguration  # noqa: E402
from app.core import Settings  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-directory", required=True, type=Path)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--observation-id", required=True)
    args = parser.parse_args()
    source = args.workspace.resolve()
    output = ROOT / "artifacts/agent-library" / (time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3))
    output.mkdir(parents=True)
    target = output / "中文 工具库验收"
    report = {"status": "started", "runs": []}
    logging.disable(logging.CRITICAL)
    from loguru import logger
    logger.remove()
    before = domain_hash(source / "yzpt.db")
    try:
        copy_metadata(source, target)
        original = Settings(args.config_directory)
        config = ModelConfiguration(original).read()
        settings = MetadataSettings(original, target, config.max_requests, config.max_runtime_seconds)
        settings.write({"agent_read_only": False})
        ModelConfiguration(settings).install_snapshot(config)
        from fastapi.testclient import TestClient

        from app.api import create_app
        from app.services.project_context import project_facts

        token = secrets.token_urlsafe(32)
        app = create_app(token, secrets.token_urlsafe(32), settings)
        with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
            ws = app.state.workspace
            facts = project_facts(ws, args.observation_id)
            experiment = facts["current_experiment"]
            jobs_before = {job["id"] for job in app.state.jobs.list()}
            tools_before = {row["id"] for row in ws.list("agent_script_tool")}
            report["expected"] = facts

            def run_case(prompt, expected, *, conversation=None, observation=None):
                started = time.monotonic()
                run = request_json(client, "POST", "/agent/runs", {
                    "request_id": secrets.token_hex(16), "prompt": prompt,
                    "observation_id": observation, "experiment_id": experiment["id"],
                    "conversation_id": conversation,
                })
                while True:
                    run = request_json(client, "GET", "/agent/runs/" + run["id"])
                    if run["status"] not in {"queued", "running", "waiting_job"}:
                        break
                    if time.monotonic() - started > 180:
                        request_json(client, "POST", "/agent/runs/" + run["id"] + ":cancel", {})
                        raise RuntimeError("acceptance_deadline")
                    time.sleep(.2)
                stream = client.get(f"/api/v1/agent/runs/{run['id']}/stream").text
                (output / (run["id"] + ".sse")).write_text(stream, encoding="utf-8")
                chunks = stream_chunks(stream)
                answer = "".join(item.get("delta", "") for item in chunks if item.get("type") == "text-delta")
                report["runs"].append({"prompt": prompt, "status": run["status"], "answer": answer,
                    "usage": run["usage"], "seconds": time.monotonic() - started,
                    "observation_id": observation, "experiment_id": experiment["id"],
                    "tools": [item["toolName"] for item in chunks if item.get("type") == "tool-input-available"]})
                assert run["status"] == "completed", "query_failed"
                assert str(expected) in answer, "fresh_fact_missing"
                assert run["usage"]["tool_calls"] == 0, "unnecessary_tool_call"
                assert run["usage"]["requests"] == 1, "unnecessary_model_roundtrip"
                return run

            initial = run_case("当前实验名称是什么？", experiment["name"], observation=args.observation_id)
            run_case("当前实验名称是什么？", experiment["name"])
            run_case("当前观测中有多少个数字小区？", facts["observation_plot_count"], observation=args.observation_id)
            run_case("当前实验有几次观测记录？", facts["experiment_observation_count"])
            # Rename only the isolated metadata copy, then reuse the old conversation.
            renamed = experiment["name"] + " · 名称刷新验收"
            ws.update("experiment", experiment["id"], {"name": renamed})
            run_case("现在当前实验名称是什么？", renamed, conversation=initial["conversation_id"], observation=args.observation_id)
            assert {job["id"] for job in app.state.jobs.list()} == jobs_before, "unexpected_job"
            assert {row["id"] for row in ws.list("agent_script_tool")} == tools_before, "unexpected_script"
            report["status"] = "passed"
    except Exception as error:
        report.update(status="failed", failure_type=type(error).__name__, failure_code=getattr(error, "code", None))
        if isinstance(error, (AssertionError, RuntimeError)):
            report["failure_code"] = str(error)
    finally:
        report["source_domain_unchanged"] = domain_hash(source / "yzpt.db") == before
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": report["status"], "report": str(output / "report.json")}))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
