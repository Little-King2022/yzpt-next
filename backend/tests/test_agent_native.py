import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from app.agent.native import NativeExecutionRequest, NativeExecutor, discover_powershell


def test_native_python_unicode_logs_exit_and_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-script")
    root = tmp_path / "中文 工作区"
    result = NativeExecutor(root).execute(
        NativeExecutionRequest(
            run_id="unicode",
            script="""import json, os, sys, rasterio
print(json.dumps({'python': sys.executable, 'version': sys.version,
                  'cwd': os.getcwd(), 'prefix': sys.prefix,
                  'secret': os.getenv('OPENAI_API_KEY')}, ensure_ascii=False))
print('中文标准输出')
print('中文错误输出', file=sys.stderr)
sys.exit(7)
""",
        )
    )
    assert result.state == "failed" and result.exit_code == 7
    assert result.stdout and result.stderr
    assert "中文标准输出" in result.stdout.preview
    assert "中文错误输出" in result.stderr.preview
    info = json.loads(result.stdout.preview.splitlines()[0])
    assert Path(info["python"]) == Path(sys.executable)
    assert Path(info["prefix"]) == Path(sys.prefix)
    assert "3.11." in info["version"]
    assert info["secret"] is None
    assert "中文 工作区" in info["cwd"]
    manifest = json.loads((root / result.manifest_ref).read_text(encoding="utf-8"))
    assert manifest["exit_code"] == 7
    assert "OPENAI_API_KEY" not in manifest["environment_names"]
    assert Path(result.interpreter).is_absolute()


def test_native_output_truncation_preserves_full_log(tmp_path):
    result = NativeExecutor(tmp_path).execute(
        NativeExecutionRequest(
            run_id="large",
            script="print('开头' + 'x' * 20000 + '结尾')",
            output_limit_bytes=512,
        )
    )
    assert result.state == "succeeded" and result.stdout
    assert result.stdout.truncated and result.stdout.bytes > 20000
    assert "开头" in result.stdout.preview and "结尾" in result.stdout.preview
    assert len(result.stdout.preview) < 600
    assert len((tmp_path / result.stdout.path).read_bytes()) == result.stdout.bytes


@pytest.mark.parametrize("reason", ["timeout", "cancel"])
def test_native_terminates_descendants(tmp_path, reason):
    root = tmp_path / "取消 中文目录"
    root.mkdir()
    cancel = threading.Event()
    timer = None
    if reason == "cancel":
        timer = threading.Timer(1.5, cancel.set)
        timer.start()
    result = NativeExecutor(root).execute(
        NativeExecutionRequest(
            run_id="tree",
            timeout_seconds=1.5 if reason == "timeout" else 20,
            script="""import json, pathlib, subprocess, sys, time
child_script = pathlib.Path('child.py')
child_script.write_text('import time\\ntime.sleep(60)\\n', encoding='utf-8')
child = subprocess.Popen([sys.executable, str(child_script)])
print(json.dumps({'pid': child.pid}), flush=True)
time.sleep(60)
""",
        ),
        cancel,
    )
    if timer:
        timer.cancel()
    assert result.state == ("timed_out" if reason == "timeout" else "cancelled")
    assert result.stdout
    child_pid = json.loads(result.stdout.preview)["pid"]
    deadline = time.monotonic() + 5
    while psutil.pid_exists(child_pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not psutil.pid_exists(child_pid)
    assert result.pid and not psutil.pid_exists(result.pid)


@pytest.mark.skipif(os.name != "nt", reason="Native Windows PowerShell verification")
@pytest.mark.parametrize("legacy", [False, True])
def test_native_powershell_unicode_and_version(tmp_path, legacy):
    shell = (
        Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if legacy
        else discover_powershell()
    )
    result = NativeExecutor(tmp_path / "中文 PowerShell", shell).execute(
        NativeExecutionRequest(
            run_id="powershell",
            language="powershell",
            script="param([string]$Name)\n[Console]::WriteLine('中文输出' + $Name); "
            "[Console]::Error.WriteLine('中文错误'); $PSVersionTable.PSVersion.ToString()",
            argv=[" 参数"],
        )
    )
    assert result.state == "succeeded", result.model_dump()
    assert result.stdout and result.stderr
    assert "中文输出" in result.stdout.preview
    assert "中文错误" in result.stderr.preview
    assert result.stdout.preview.strip().splitlines()[-1][0].isdigit()
    assert Path(result.interpreter) == shell
    assert result.interpreter_version
    if legacy:
        assert result.interpreter_version.startswith("5.1.")
    assert "中文输出 参数" in result.stdout.preview
    assert result.script_ref
    assert (
        (tmp_path / "中文 PowerShell" / result.script_ref).read_bytes().startswith(b"\xef\xbb\xbf")
    )


def test_async_cancellation_waits_for_process_cleanup(tmp_path):
    executor = NativeExecutor(tmp_path)

    async def scenario():
        task = asyncio.create_task(
            executor.execute_async(
                NativeExecutionRequest(
                    run_id="async",
                    script="import time\nprint('started', flush=True)\ntime.sleep(60)",
                )
            )
        )
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    manifest = next(tmp_path.glob("results/agent/async/*/execution.json"))
    record = json.loads(manifest.read_text(encoding="utf-8"))
    assert record["state"] == "cancelled"
    assert not psutil.pid_exists(record["pid"])


def test_native_rejects_path_escape_and_secret_environment():
    with pytest.raises(ValueError):
        NativeExecutionRequest(run_id="../escape", script="pass")
    with pytest.raises(ValueError):
        NativeExecutionRequest(run_id="run", script="pass", environment={"API_KEY": "secret"})


def test_invalid_cwd_preserves_failed_execution_record(tmp_path):
    result = NativeExecutor(tmp_path).execute(
        NativeExecutionRequest(
            run_id="invalid",
            script="pass",
            cwd=str(tmp_path / "missing"),
        )
    )
    assert result.state == "failed" and result.error
    assert "工作目录不存在" in result.error
    assert (tmp_path / result.manifest_ref).is_file()
