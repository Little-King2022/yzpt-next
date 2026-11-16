"""Opt-in MiniMax/provider proposal acceptance on an isolated real metadata copy."""

from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import secrets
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-directory", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--verify-report", type=Path)
    args = parser.parse_args()
    previous = (
        json.loads(args.verify_report.read_text(encoding="utf-8")) if args.verify_report else None
    )
    source = args.workspace.resolve()
    output = (
        ROOT
        / "artifacts/agent-proposal"
        / (time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3))
    )
    output.mkdir(parents=True)
    target = (
        Path(previous["workspace_copy"]).resolve() if previous else output / "中文 小区提议项目"
    )
    if previous and not target.is_relative_to((ROOT / "artifacts").resolve()):
        parser.error("verification requires an isolated workspace under artifacts")
    report = {
        "status": "started",
        "source": str(source),
        "workspace_copy": str(target),
        "verification_only": bool(previous),
    }
    logging.disable(logging.CRITICAL)
    from loguru import logger

    logger.remove()
    try:
        report["source_db_before"] = (
            file_hash(source / "yzpt.db") if previous else copy_metadata(source, target)
        )
        original = Settings(args.config_directory)
        settings = MetadataSettings(original, target, 12, 240)
        settings.write(
            {
                "agent_read_only": False,
                "agent_model": ModelConfiguration(original)
                .read()
                .model_copy(
                    update={
                        "max_requests": 12,
                        "max_tool_calls": 30,
                        "max_tokens": 300000,
                        "max_runtime_seconds": 240,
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
            observation = runtime.ws.list("observation")[0]
            before = (
                previous["plots_before"]
                if previous
                else request_json(client, "GET", "/plots?observation_id=" + observation["id"])
            )
            selected = before["features"][0]
            name = str(selected["properties"].get("name", "")) + "·复核"
            report["plots_before"] = before
            started = time.monotonic()
            if previous:
                run = request_json(client, "GET", "/agent/runs/" + previous["run_id"])
                report["original_model_seconds"] = previous["seconds"]
            else:
                run = request_json(
                    client,
                    "POST",
                    "/agent/runs",
                    {
                        "request_id": "proposal-" + secrets.token_hex(12),
                        "observation_id": observation["id"],
                        "prompt": (
                            f"在本次隔离副本中，将小区ID {selected['id']} 的名称改为“{name}”。"
                            "先读取当前小区与草稿版本，再使用已有小区提议能力完成修改。"
                            "这是已授权的名称调整，无冲突就直接保存；只改这一处名称，保留全部几何、编号与其他属性。"
                            "不要使用原生命令或直接SQL改库，不需要分析影像或生成指标。最后报告实际保存版本和提议结果。"
                        ),
                    },
                )
            report["run_id"] = run["id"]
            while True:
                run = request_json(client, "GET", "/agent/runs/" + run["id"])
                if run["status"] not in {"queued", "running", "waiting_job"}:
                    break
                if time.monotonic() - started > 260:
                    request_json(
                        client,
                        "POST",
                        f"/agent/runs/{run['id']}:cancel",
                        {"request_id": "deadline"},
                    )
                    raise RuntimeError("acceptance_deadline")
                time.sleep(0.2)
            report.update(run=run, seconds=time.monotonic() - started)
            stream = client.get(f"/api/v1/agent/runs/{run['id']}/stream").text
            (output / "public-stream.sse").write_text(stream, encoding="utf-8")
            chunks = stream_chunks(stream)
            report["tools"] = [
                item["toolName"] for item in chunks if item.get("type") == "tool-input-available"
            ]
            after = request_json(client, "GET", "/plots?observation_id=" + observation["id"])
            expected = copy.deepcopy(before)
            expected["features"][0]["properties"]["name"] = name
            assert after["features"] == expected["features"], "unexpected_plot_changes"
            assert after["revision"] == before["revision"] + 1, "revision_not_incremented_once"
            proposals = request_json(client, "GET", "/agent/snapshot")["proposals"]
            proposals = [item for item in proposals if item["run_id"] == run["id"]]
            assert len(proposals) == 1 and proposals[0]["state"] == "applied", (
                "proposal_not_applied_once"
            )
            assert {"read_plot_context", "propose_plot_changes"}.issubset(report["tools"]), (
                "proposal_tools_missing"
            )
            assert run["status"] == "completed", "model_not_completed"
            report.update(
                proposals=proposals,
                revision_after=after["revision"],
                only_requested_name_changed=True,
            )
            app.state.access.grant(str(target))
            request_json(client, "POST", "/workspace/close")
            request_json(client, "POST", "/workspace/open", {"path": str(target)})
            reopened = request_json(client, "GET", "/plots?observation_id=" + observation["id"])
            assert reopened == after, "reopened_plots_changed"
            report["reopen_preserved"] = True
            report["status"] = "passed"
    except Exception as error:
        report.update(
            status="failed",
            error_type=type(error).__name__,
            error_code=getattr(error, "code", None),
        )
    finally:
        report["source_db_after"] = file_hash(source / "yzpt.db")
        report["source_unchanged"] = report.get("source_db_before") == report["source_db_after"]
        if not report["source_unchanged"]:
            report["status"] = "failed"
        (output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps({"status": report["status"], "report": str(output / "report.json")}))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
    raise SystemExit(main())
