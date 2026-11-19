"""Verify office authoring with the configured real provider in a new isolated workspace."""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.config import ModelConfiguration
from app.api import create_app
from app.core import Settings
from fastapi.testclient import TestClient


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-directory", required=True, type=Path)
    args = parser.parse_args()
    output = ROOT / "artifacts/agent-office" / (time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3))
    output.mkdir(parents=True)
    original = ModelConfiguration(Settings(args.config_directory))
    config = original.read().model_copy(update={"max_requests": 16, "max_tool_calls": 40, "max_runtime_seconds": 240})
    config_directory = tempfile.TemporaryDirectory(prefix="yzpt-office-settings-")
    settings = Settings(Path(config_directory.name))
    ModelConfiguration(settings).install_snapshot(config, original.settings)
    settings.write({"agent_memory": {"enabled": False}, "agent_mcp_connections": []})
    app = create_app("office-acceptance", "office-desktop", settings)
    report = {"status": "running", "model": config.model_id, "cases": []}
    with TestClient(app, headers={"Authorization": "Bearer office-acceptance"}) as client:
        workspace = output / "中文 办公验收"
        app.state.access.grant(str(workspace))
        response = client.post("/api/v1/workspace/create", json={
            "path": str(workspace), "name": "办公验收", "code": "OFFICE", "region_code": "320682",
        })
        response.raise_for_status()
        for format, label in [("docx", "Word"), ("xlsx", "Excel"), ("pdf", "PDF")]:
            response = client.post("/api/v1/agent/runs", json={
                "request_id": secrets.token_hex(12),
                "prompt": f"生成一份{label}办公文档，标题为办公能力验收，包含小区记录表，列为小区、覆盖度，两行分别为P001、0和P002、0.78。这些是明确的验收输入，请保持原值。保存文件并交付给我。",
            })
            response.raise_for_status()
            run = response.json()
            deadline = time.monotonic() + 250
            while run["status"] in {"queued", "running", "waiting_job"}:
                if time.monotonic() > deadline:
                    client.post(f"/api/v1/agent/runs/{run['id']}:cancel", json={})
                    break
                time.sleep(.3)
                run = client.get(f"/api/v1/agent/runs/{run['id']}").json()
            artifacts = [item for item in client.get('/api/v1/agent/snapshot').json()['artifacts']
                         if item.get('run_id') == run['id'] and str(item.get('path_rel', '')).endswith('.' + format)]
            tools = []
            for line in client.get(f"/api/v1/agent/runs/{run['id']}/stream").text.splitlines():
                if line.startswith('data: {'):
                    event = json.loads(line[6:])
                    if event.get('type') == 'tool-input-available':
                        tools.append(event['toolName'])
            case = {"format": format, "run_id": run['id'], "status": run['status'],
                    "usage": run['usage'], "tools": tools, "artifacts": artifacts,
                    "content_accessible": bool(artifacts) and all(client.get(
                        f"/api/v1/agent/artifacts/{item['id']}/content").status_code == 200 for item in artifacts)}
            report['cases'].append(case)
            (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({"format": format, "status": case['status'], "artifacts": len(artifacts)}), flush=True)
    report['status'] = 'passed' if all(case['status'] == 'completed' and case['content_accessible'] for case in report['cases']) else 'failed'
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({"status": report['status'], "report": str(output / 'report.json')}))
    config_directory.cleanup()
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
