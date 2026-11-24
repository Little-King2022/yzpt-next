"""Real configured-model acceptance against an isolated metadata-only workspace copy.

Run with the managed backend Python. No model doubles are installed by this script.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.config import ModelConfiguration  # noqa: E402
from app.agent.credentials import read_credential  # noqa: E402
from app.core import Settings  # noqa: E402


class AcceptanceFailure(Exception):
    def __init__(self, code: str):
        self.code = code


class MetadataSettings(Settings):
    """Use original protected credentials without writing the original app configuration."""

    def __init__(self, original: Settings, workspace: Path, max_requests: int, max_runtime: float):
        self.directory, self.path = original.directory, original.path
        self.lock = threading.RLock()
        self._data = copy.deepcopy(original.read())
        model = ModelConfiguration(original).read().model_copy(update={
            "max_requests": min(max_requests, 8), "max_runtime_seconds": min(max_runtime, 180),
            "max_tool_calls": 20,
        })
        self._data.update(
            last_workspace=str(workspace), recent=[],
            agent_read_only=True, agent_mcp_connections=[],
        )
        ModelConfiguration(self).install_snapshot(model)

    def read(self) -> dict:
        return copy.deepcopy(self._data)

    def write(self, update: dict) -> dict:
        with self.lock:
            self._data.update(copy.deepcopy(update))
            return self.read()


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def copy_metadata(source: Path, target: Path) -> str:
    database = source / "yzpt.db"
    if not database.is_file():
        raise AcceptanceFailure("workspace_database_missing")
    before = file_hash(database)
    target.mkdir(parents=True, exist_ok=False)
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as original:
        with sqlite3.connect(target / "yzpt.db") as destination:
            original.backup(destination)
    # No raster, vector, model or external image path is linked into the copy.
    for name in ("results", "cache"):
        (target / name).mkdir()
    return before


def request_json(client, method: str, path: str, body: dict | None = None):
    response = client.request(method, "/api/v1" + path, json=body)
    if response.status_code >= 400:
        try:
            code = response.json().get("code", "api_request_failed")
        except ValueError:
            code = "api_request_failed"
        raise AcceptanceFailure(str(code))
    return response.json()


def stream_chunks(text: str) -> list[dict]:
    chunks = []
    done = False
    for line in text.splitlines():
        if not line.startswith("data: "):
            continue
        data = line[6:]
        if data == "[DONE]":
            done = True
        else:
            chunks.append(json.loads(data))
    if not done:
        raise AcceptanceFailure("ui_stream_incomplete")
    return chunks


def tool_evidence(chunks: list[dict], expected: dict) -> dict:
    calls = {item["toolCallId"]: item for item in chunks if item.get("type") == "tool-input-available"}
    outputs = {item["toolCallId"]: item.get("output") for item in chunks
               if item.get("type") == "tool-output-available"}
    allowed = {"read_workspace_context", "read_observation", "discover_capabilities", "write_plan", "read_plan"}
    for call in calls.values():
        name = call["toolName"]
        if name == "load_capability":
            if call.get("input", {}).get("id") not in {"observation-inspection", "quality-review"}:
                raise AcceptanceFailure("non_readonly_capability_requested")
        elif name not in allowed:
            raise AcceptanceFailure("non_readonly_tool_requested")
    names = [call["toolName"] for call in calls.values()]
    if "read_workspace_context" not in names:
        raise AcceptanceFailure("workspace_context_tool_missing")
    matched = []
    for identifier, call in calls.items():
        if call["toolName"] != "read_observation" or call.get("input", {}).get("observation_id") != expected["id"]:
            continue
        output = outputs.get(identifier)
        if not isinstance(output, dict):
            continue
        for key in ("id", "name", "revision", "plot_revision", "dataset_count"):
            if output.get(key) != expected[key]:
                raise AcceptanceFailure("observation_tool_result_mismatch")
        actual = {item["id"]: item for item in output.get("datasets", [])}
        for dataset in expected["datasets"]:
            if dataset["id"] not in actual:
                raise AcceptanceFailure("dataset_tool_result_missing")
            for key in ("revision", "kind", "crs", "size_bytes", "metadata"):
                if actual[dataset["id"]].get(key) != dataset[key]:
                    raise AcceptanceFailure("dataset_tool_result_mismatch")
        matched.append(identifier)
    if not matched:
        raise AcceptanceFailure("observation_tool_roundtrip_missing")
    return {"tool_names": names, "matched_read_calls": matched, "calls": list(calls.values()),
            "observation": expected}


def exercise(arguments, output: Path, report: dict) -> None:
    from fastapi.testclient import TestClient

    from app.api import create_app
    from app.services.observations import observation_summary

    original = Settings(arguments.config_directory.resolve())
    source_model = ModelConfiguration(original).view()
    if not source_model.configured:
        raise AcceptanceFailure(source_model.reason or "model_not_configured")
    if arguments.expected_model and source_model.config.model_id != arguments.expected_model:
        raise AcceptanceFailure("configured_model_mismatch")
    report["model"] = source_model.config.model_dump(mode="json")
    report["credential_available"] = source_model.credential_available
    workspace = output / "中文 只读元信息工作区"
    report["source_db_sha256_before"] = copy_metadata(arguments.workspace.resolve(), workspace)
    report["workspace_copy"] = str(workspace)
    settings = MetadataSettings(original, workspace, arguments.max_requests, arguments.max_runtime)
    report["model"] = ModelConfiguration(settings).read().model_dump(mode="json")
    report["tool_policy"] = "read_only"
    token = secrets.token_urlsafe(32)
    app = create_app(token, secrets.token_urlsafe(32), settings)
    with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
        runtime = app.state.agent_runtime
        observations = request_json(client, "GET", "/observations")
        observation_id = arguments.observation_id or (observations[0]["id"] if observations else None)
        if not observation_id:
            raise AcceptanceFailure("observation_missing")
        expected = observation_summary(runtime.ws, observation_id).model_dump(mode="json")
        report["observation"] = expected
        report["source_dataset_bytes"] = sum(item["size_bytes"] for item in expected["datasets"])
        if arguments.preflight:
            report.update(status="preflight_passed", real_model_request_sent=False)
            return
        before_jobs = {item["id"] for item in runtime.jobs.list()}
        body = {
            "request_id": "real-readonly-" + secrets.token_hex(12), "observation_id": observation_id,
            "prompt": (
                "执行一次严格只读的模型验收。必须实际调用 read_workspace_context，随后调用 "
                f"read_observation(observation_id='{observation_id}') 读取已保存元信息。"
                "用简洁中文回答观测名称、数据集数量及实际CRS和波段/尺寸。显示完整的观测 ID 和各数据集 ID。"
                "缺失字段写未知。只读元信息，不读像元，不计算、不创建产物、不加载计算或文件能力，"
                "不调用原生命令、MCP或子Agent，不展示思考过程，也不虚构测量或农业准确率。"
            ),
        }
        started = time.perf_counter()
        report["real_model_request_sent"] = True
        run = request_json(client, "POST", "/agent/runs", body)
        report["run_id"] = run["id"]
        deadline = time.monotonic() + min(arguments.max_runtime, 180) + 15
        while True:
            run = request_json(client, "GET", "/agent/runs/" + run["id"])
            if run["status"] not in {"queued", "running", "waiting_job"}:
                break
            if time.monotonic() >= deadline:
                request_json(client, "POST", f"/agent/runs/{run['id']}:cancel", {
                    "request_id": "acceptance-timeout-" + run["id"],
                })
                raise AcceptanceFailure("acceptance_timeout")
            time.sleep(0.2)
        report.update(wall_seconds=time.perf_counter() - started, run_status=run["status"],
                      error_code=run.get("error_code"), usage=run.get("usage", {}))
        if run["status"] != "completed":
            raise AcceptanceFailure(run.get("error_code") or "model_run_incomplete")
        response = client.get(f"/api/v1/agent/runs/{run['id']}/stream")
        if response.status_code != 200 or response.headers.get("x-vercel-ai-ui-message-stream") != "v1":
            raise AcceptanceFailure("ui_stream_protocol_mismatch")
        chunks = stream_chunks(response.text)
        evidence = tool_evidence(chunks, expected)
        answer = "".join(item.get("delta", "") for item in chunks if item.get("type") == "text-delta")
        if len(re.findall(r"[\u3400-\u9fff]", answer)) < 4:
            raise AcceptanceFailure("chinese_answer_missing")
        if any(item.get("type", "").startswith("reasoning") for item in chunks):
            raise AcceptanceFailure("private_reasoning_exposed")
        events_before = runtime.repository.list_events(run["id"], limit=5000)
        replay = client.get(f"/api/v1/agent/runs/{run['id']}/stream")
        repeated = request_json(client, "POST", "/agent/runs", body)
        events_after = runtime.repository.list_events(run["id"], limit=5000)
        if replay.text != response.text or repeated["id"] != run["id"] or events_before != events_after:
            raise AcceptanceFailure("replay_or_idempotency_changed_execution")
        if {item["id"] for item in runtime.jobs.list()} != before_jobs:
            raise AcceptanceFailure("readonly_run_created_job")
        if runtime.ws.list("artifact", run["id"]):
            raise AcceptanceFailure("readonly_run_created_business_artifact")
        internal = runtime.repository.get_run(run["id"])
        if internal.get("tool_policy") != "read_only":
            raise AcceptanceFailure("readonly_policy_not_bound_to_run")
        report.update(
            status="completed", tool_evidence=evidence, chinese_text=answer,
            answer_semantic_review="required",
            ui_chunk_count=len(chunks), stream_replay_identical=True,
            idempotent_submit_same_run=True, additional_jobs=0,
            provider_context_required=internal.get("provider_context_required", False),
        )
        (output / "ui-stream.sse").write_text(response.text, encoding="utf-8")
        (output / "visible-answer.txt").write_text(answer, encoding="utf-8")
        if arguments.follow_up:
            follow = request_json(client, "POST", "/agent/runs", {
                "request_id": "followup-" + secrets.token_hex(12),
                "conversation_id": run["conversation_id"], "observation_id": observation_id,
                "prompt": (
                    "继续上一会话，仍严格只读。上次回答可能混淆项目ID和观测ID，请重新核对："
                    "再次实际调用read_workspace_context和"
                    f"read_observation(observation_id='{observation_id}')。"
                    "显示完整的项目 ID 和观测 ID。"
                    "最终仅输出一个JSON对象，键为project_id、observation_id、dataset_count，"
                    "值必须与这次工具实际返回一致，不增加其他内容。"
                    "不计算、不创建产物，不使用原生命令、MCP或子Agent。"
                ),
            })
            report["first_run_completed"] = True
            deadline = time.monotonic() + min(arguments.max_runtime, 180) + 15
            while True:
                follow = request_json(client, "GET", "/agent/runs/" + follow["id"])
                if follow["status"] not in {"queued", "running", "waiting_job"}:
                    break
                if time.monotonic() >= deadline:
                    raise AcceptanceFailure("followup_timeout")
                time.sleep(0.2)
            report["follow_up"] = {
                "run_id": follow["id"], "status": follow["status"],
                "error_code": follow.get("error_code"), "usage": follow.get("usage", {}),
            }
            if follow["status"] != "completed":
                raise AcceptanceFailure(follow.get("error_code") or "followup_incomplete")
            follow_response = client.get(f"/api/v1/agent/runs/{follow['id']}/stream")
            follow_chunks = stream_chunks(follow_response.text)
            follow_evidence = tool_evidence(follow_chunks, expected)
            restored = runtime.repository.get_run(follow["id"]).get("protocol_context_restored_from")
            if internal.get("provider_context_required") and restored != run["id"]:
                raise AcceptanceFailure("protected_context_not_restored")
            report["follow_up"].update(
                protocol_context_restored_from=restored,
                matched_read_calls=follow_evidence["matched_read_calls"],
                chinese_text="".join(item.get("delta", "") for item in follow_chunks
                                     if item.get("type") == "text-delta"),
            )
            answer = report["follow_up"]["chinese_text"].strip()
            if answer.startswith("```"):
                answer = "\n".join(answer.splitlines()[1:-1]).strip()
            try:
                facts = json.loads(answer)
            except ValueError:
                raise AcceptanceFailure("followup_answer_not_json") from None
            expected_facts = {
                "project_id": runtime.ws.list("project")[0]["id"],
                "observation_id": observation_id, "dataset_count": expected["dataset_count"],
            }
            report["follow_up"]["answer_facts_match"] = facts == expected_facts
            if facts != expected_facts:
                raise AcceptanceFailure("followup_answer_facts_mismatch")
            report["total_model_requests"] = sum(
                item.get("requests", 0) for item in (report["usage"], follow.get("usage", {}))
            )
            if {item["id"] for item in runtime.jobs.list()} != before_jobs:
                raise AcceptanceFailure("readonly_followup_created_job")
            (output / "followup-ui-stream.sse").write_text(follow_response.text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="真实配置模型的只读领域工具验收")
    parser.add_argument("--config-directory", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True, help="只读SQLite源工作区，将自动另建metadata副本")
    parser.add_argument("--observation-id")
    parser.add_argument("--expected-model")
    parser.add_argument("--max-requests", type=int, choices=range(1, 9), default=8)
    parser.add_argument("--max-runtime", type=float, default=180)
    parser.add_argument("--preflight", action="store_true", help="仅配置与本地元信息检查，不发送模型请求")
    parser.add_argument("--follow-up", action="store_true", help="首次通过后在同一会话增加一次真实只读恢复验收")
    parser.add_argument("--output-directory", type=Path)
    arguments = parser.parse_args(argv)
    if not 5 <= arguments.max_runtime <= 180:
        parser.error("max-runtime 必须在5至180秒之间")
    base = (ROOT / "artifacts").resolve()
    output = (arguments.output_directory or base / "agent-model" / (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(4)
    )).resolve()
    if not output.is_relative_to(base):
        parser.error("output-directory 必须位于仓库artifacts目录")
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "schema_version": 1, "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "not_started", "source_workspace": str(arguments.workspace.resolve()),
        "config_directory": str(arguments.config_directory.resolve()),
        "real_model_request_sent": False, "python": sys.version.split()[0],
        "interpreter": sys.executable, "protocol": "Vercel UI message stream v1 / SDK7",
        "dependencies": {name: version(name) for name in (
            "pydantic-ai-slim", "pydantic-ai-harness", "pydantic", "fastapi", "openai",
        )},
    }
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    from loguru import logger

    logger.remove()
    exit_code = 0
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            exercise(arguments, output, report)
    except AcceptanceFailure as error:
        report.update(status="failed", failure_code=error.code)
        exit_code = 1
    except Exception as error:
        # Never stringify raw provider exceptions or traceback locals.
        report.update(status="failed", failure_code="acceptance_error", error_type=type(error).__name__)
        exit_code = 1
    finally:
        logging.disable(previous_logging)
        logger.add(sys.stderr, diagnose=False)
        database = arguments.workspace.resolve() / "yzpt.db"
        if database.is_file() and report.get("source_db_sha256_before"):
            report["source_db_sha256_after"] = file_hash(database)
            report["source_db_unchanged"] = report["source_db_sha256_after"] == report["source_db_sha256_before"]
            if not report["source_db_unchanged"]:
                report.update(status="failed", failure_code="source_database_changed_during_acceptance")
                exit_code = 1
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        text = json.dumps(report, ensure_ascii=False, indent=2, default=str)
        try:
            original = Settings(arguments.config_directory.resolve())
            credential = read_credential(original, ModelConfiguration(original).read().credential_ref)
            if credential and credential in text:
                text = text.replace(credential, "[REDACTED]")
        except Exception:
            pass
        report_path = output / "report.json"
        report_path.write_text(text, encoding="utf-8")
        print(json.dumps({"status": report["status"], "report": str(report_path)}, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
