import importlib.util
import json
from pathlib import Path


def test_preflight_copies_metadata_and_never_sends_model_request(client, observation, capsys):
    path = Path(__file__).parents[2] / "resources/tools/accept_agent_model.py"
    spec = importlib.util.spec_from_file_location("accept_agent_model", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    runtime = client.app.state.agent_runtime
    runtime.settings.write({"agent_model": {
        "provider": "openai-compatible", "model_id": "preflight-only-not-a-real-model",
        "base_url": "http://127.0.0.1:1/v1",
    }})
    code = module.main([
        "--workspace", str(runtime.ws.require()),
        "--config-directory", str(runtime.settings.directory), "--preflight",
    ])
    assert code == 0
    stdout = capsys.readouterr().out
    result = json.loads(stdout.strip().splitlines()[-1])
    report = json.loads(Path(result["report"]).read_text("utf-8"))
    assert report["status"] == "preflight_passed" and not report["real_model_request_sent"]
    assert report["source_db_unchanged"] and report["observation"]["id"] == observation["observation"]["id"]
    assert report["workspace_copy"] != str(runtime.ws.require())
    assert not (Path(report["workspace_copy"]) / "rasters").exists()
    assert runtime.repository.list_runs() == []
