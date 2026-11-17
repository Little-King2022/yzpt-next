"""Real configured-model navigation acceptance on an isolated metadata-only project copy."""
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
    args = parser.parse_args()
    source = args.workspace.resolve()
    output = ROOT / "artifacts/agent-navigation" / (time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3))
    output.mkdir(parents=True)
    report = {"status": "started", "runs": []}
    before = domain_hash(source / "yzpt.db")
    logging.disable(logging.CRITICAL)
    from loguru import logger
    logger.remove()
    try:
        target = output / "中文 导航验收"
        copy_metadata(source, target)
        original = Settings(args.config_directory)
        config = ModelConfiguration(original).read().model_copy(update={
            "max_requests": 12, "max_tool_calls": 48, "max_runtime_seconds": 180,
        })
        settings = MetadataSettings(original, target, 12, 180)
        settings.write({"agent_read_only": True, "agent_model": config.model_dump(mode="json")})
        from app.api import create_app
        from fastapi.testclient import TestClient

        token = secrets.token_hex(32)
        app = create_app(token, secrets.token_hex(32), settings)
        with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
            copied_before = domain_hash(target / "yzpt.db")

            def run_case(prompt, conversation=None):
                started = time.monotonic()
                run = request_json(client, "POST", "/agent/runs", {
                    "request_id": secrets.token_hex(16), "prompt": prompt, "conversation_id": conversation,
                })
                while run["status"] in {"queued", "running", "waiting_job"}:
                    if time.monotonic() - started > 190:
                        request_json(client, "POST", f"/agent/runs/{run['id']}:cancel", {})
                        raise RuntimeError("navigation_deadline")
                    time.sleep(.2)
                    run = request_json(client, "GET", "/agent/runs/" + run["id"])
                chunks = stream_chunks(client.get(f"/api/v1/agent/runs/{run['id']}/stream").text)
                tools = [item for item in chunks if item.get("type") == "tool-input-available"]
                results = [item.get("output") for item in chunks if item.get("type") == "tool-output-available"]
                surfaces = request_json(client, "GET", f"/agent/runs/{run['id']}/surfaces")
                errors = [item.get("error") for item in results if isinstance(item, dict) and item.get("error")]
                report["runs"].append({"prompt": prompt, "run_id": run["id"], "status": run["status"],
                    "seconds": round(time.monotonic() - started, 2), "usage": run["usage"],
                    "tools": [item["toolName"] for item in tools], "errors": errors,
                    "answer": "".join(item.get("delta", "") for item in chunks if item.get("type") == "text-delta"),
                    "surfaces": surfaces})
                (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                assert run["status"] == "completed", "run_not_completed"
                assert not errors, "tool_error"
                return run, surfaces, tools

            first, first_surfaces, first_calls = run_case("你能帮我打开哪些页面？都列举出来")
            assert not first_surfaces, "premature_render_on_listing_question"
            assert not any(item["toolName"] == "read_observation" for item in first_calls), "unnecessary_observation_scan"
            _, surfaces, calls = run_case("生成可点击的跳转按钮", first["conversation_id"])
            assert any(item["toolName"] == "show_classic_pages" for item in calls), "batch_tool_not_used"
            assert not any(item["toolName"] == "render_ui" for item in calls), "unnecessary_raw_renderer"
            active = [item for item in surfaces if not item["deleted"]]
            assert len(active) == 1, "duplicate_or_missing_navigation_surface"
            links = [node for node in active[0]["components"].values() if node["component"] == "ClassicLink"]
            assert len(links) > 1, "missing_batch_links"
            assert report["runs"][-1]["usage"]["requests"] <= 6, "too_many_roundtrips"
            report["pages"] = sorted({link["page"] for link in links})
            report["link_count"] = len(links)
            report["copied_domain_unchanged"] = copied_before == domain_hash(target / "yzpt.db")
            assert report["copied_domain_unchanged"], "business_data_changed"
            report["status"] = "passed"
    except Exception as error:
        report.update(status="failed", failure_type=type(error).__name__)
        if isinstance(error, (AssertionError, RuntimeError)):
            report["failure_code"] = str(error)
    finally:
        report["source_domain_unchanged"] = before == domain_hash(source / "yzpt.db")
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": report["status"], "report": str(output / "report.json")}))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
