"""Schema/history imports must not initialize unrelated execution dependencies."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(("module", "deferred"), [
    ("app.agent.model_retries", "pydantic_ai.models.openai"),
    ("app.agent.recommendations", "pydantic_ai.models.openai"),
    ("app.legacy_models.schemas", "app.legacy_models.lodging"),
    ("app.pointcloud.schemas", "app.pointcloud.kernel"),
    ("app.analysis.schemas", "scipy"),
    ("app.agent.mcp", "mcp"),
    ("app.agent.runtime", "pydantic_ai_harness.compaction"),
    ("app.agent.live_frames", "pydantic_ai"),
])
def test_schema_and_history_imports_defer_execution_modules(tmp_path, module, deferred):
    # A fresh interpreter prevents the test runner's API fixtures from masking eager imports.
    script = tmp_path / "check_import.py"
    script.write_text(
        "import importlib, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "importlib.import_module(sys.argv[2])\n"
        "assert sys.argv[3] not in sys.modules, sys.argv[3]\n",
        "utf-8",
    )
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(script), str(backend), module, deferred],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_execution_modules_keep_previous_function_exports():
    from app import legacy_models, pointcloud
    from app.legacy_models.lodging import grayscale_threshold
    from app.pointcloud.kernel import METHOD_VERSION, extract_leaves

    assert legacy_models.grayscale_threshold is grayscale_threshold
    assert pointcloud.METHOD_VERSION == METHOD_VERSION
    assert pointcloud.extract_leaves is extract_leaves


def test_disabled_mcp_connections_do_not_load_client_adapters(tmp_path):
    script = tmp_path / "check_disabled_mcp.py"
    script.write_text(
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from app.agent.mcp import MCPConnection, mcp_client_toolsets\n"
        "from app.core import UserError\n"
        "disabled = MCPConnection(id='unused', url='http://127.0.0.1:1')\n"
        "assert mcp_client_toolsets([]) == []\n"
        "assert mcp_client_toolsets([disabled]) == []\n"
        "try:\n"
        " mcp_client_toolsets([disabled, disabled])\n"
        "except UserError as error:\n"
        " assert error.code == 'mcp_duplicate_connection'\n"
        "else:\n"
        " raise AssertionError('Duplicate IDs must still be rejected')\n"
        "assert 'fastmcp' not in sys.modules\n"
        "assert 'pydantic_ai.mcp' not in sys.modules\n",
        "utf-8",
    )
    result = subprocess.run(
        [sys.executable, str(script), str(Path(__file__).resolve().parents[1])],
        capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"}, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_fresh_application_reads_home_history_without_execution_adapters(tmp_path):
    script = tmp_path / "check_startup.py"
    script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from fastapi.testclient import TestClient\n"
        "from app.api import create_app\n"
        "from app.core import Settings\n"
        "directory = Path(sys.argv[2])\n"
        "(directory / 'bot').mkdir(parents=True)\n"
        "(directory / 'bot/bot_config.json').write_text(json.dumps({\n"
        " 'proactive_enabled': False, 'heartbeat_enabled': False, 'wechat_push_enabled': False\n"
        "}), 'utf-8')\n"
        "app = create_app('test-token', 'test-desktop', Settings(directory))\n"
        "with TestClient(app, headers={'Authorization': 'Bearer test-token'}) as client:\n"
        " assert client.get('/health?probe_gpu=false').status_code == 200\n"
        " assert client.get('/api/v1/agent/snapshot', headers={'X-Agent-Scope': 'home'}).status_code == 200\n"
        " repository = app.state.home_runtime.repository\n"
        " run = repository.create_run('history-import', {'prompt': 'history'}, {})\n"
        " repository.update_run(run['id'], status='completed', public_identifiers_filtered=True)\n"
        " for event in ({'type': 'TEXT_MESSAGE_START', 'messageId': 'answer', 'role': 'assistant'},\n"
        "               {'type': 'TEXT_MESSAGE_CONTENT', 'messageId': 'answer', 'delta': 'saved answer'},\n"
        "               {'type': 'TEXT_MESSAGE_END', 'messageId': 'answer'}):\n"
        "  repository.append_event(run['id'], 'agui', event)\n"
        " response = client.get('/api/v1/agent/runs/' + run['id'] + '/display', headers={'X-Agent-Scope': 'home'})\n"
        " assert response.status_code == 200, response.text\n"
        " assert any(event.get('delta') == 'saved answer' for event in response.json()['events'])\n"
        " for name in ('app.agent.mcp_server', 'pydantic_ai.mcp', 'pydantic_ai.ui.ag_ui',\n"
        "              'pydantic_ai_harness.compaction', 'pydantic_ai_harness.planning',\n"
        "              'pydantic_ai_harness.subagents'):\n"
        "  assert name not in sys.modules, name\n",
        "utf-8",
    )
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(script), str(backend), str(tmp_path / "settings")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
