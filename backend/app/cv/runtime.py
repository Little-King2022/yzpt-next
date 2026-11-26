"""The separately installed cv-train runtime and its supervised runner processes (D-71)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import psutil
from pydantic import BaseModel, Field

from ..core import UserError, now

SPEC = Path(__file__).resolve().parents[3] / "resources" / "runtimes" / "cv-train"
RUNNER = Path(__file__).with_name("runner.py")
PREFIX = "@@YZPT "
RUNNER_CANCEL_GRACE = 15
RUNNER_TREE_GRACE = 5
RUNNER_LOG_GRACE = 10
CV_WORKER_CANCEL_GRACE = RUNNER_CANCEL_GRACE + RUNNER_TREE_GRACE + RUNNER_LOG_GRACE + 2


class RuntimeDevice(BaseModel):
    index: int
    name: str
    memory_mb: int


class CvRuntimeStatus(BaseModel):
    state: str = Field(description="missing, installed or broken")
    path: str
    interpreter: str | None = None
    spec_available: bool
    lock_sha256: str | None = None
    installed_lock_sha256: str | None = None
    outdated: bool = False
    python: str | None = None
    torch: str | None = None
    ultralytics: str | None = None
    transformers: str | None = None
    cuda_available: bool = False
    cuda_version: str | None = None
    devices: list[RuntimeDevice] = Field(default_factory=list)
    probed_at: str | None = None
    reason: str | None = None


def runtime_root() -> Path:
    override = os.environ.get("YZPT_CV_RUNTIME")
    if override:
        return Path(override)
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "YZPT/runtime/cv-train"
    return Path(os.environ.get("YZPT_CONFIG", Path.home() / ".yzpt")) / "runtime/cv-train"


def interpreter() -> Path:
    environment = runtime_root() / ".venv"
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _lock_digest() -> str | None:
    import hashlib

    lock = SPEC / "uv.lock"
    return hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else None


def status() -> CvRuntimeStatus:
    root = runtime_root()
    python = interpreter()
    record_path = root / "runtime.json"
    record = {}
    if record_path.is_file():
        try:
            record = json.loads(record_path.read_text("utf-8"))
        except (OSError, ValueError):
            record = {}
    lock = _lock_digest()
    result = CvRuntimeStatus(
        state="missing", path=str(root), spec_available=(SPEC / "pyproject.toml").is_file(),
        lock_sha256=lock,
    )
    if not python.is_file():
        result.reason = "训练运行时未安装"
        return result
    probe = record.get("probe") or {}
    result.interpreter = str(python)
    result.installed_lock_sha256 = record.get("lock_sha256")
    result.outdated = bool(lock and record.get("lock_sha256") and lock != record["lock_sha256"])
    if not probe:
        result.state, result.reason = "broken", "训练运行时未完成校验"
        return result
    result.state = "installed"
    result.probed_at = record.get("probed_at")
    for key in ("python", "torch", "ultralytics", "transformers", "cuda_available", "cuda_version"):
        setattr(result, key, probe.get(key))
    result.devices = [RuntimeDevice.model_validate(item) for item in probe.get("devices", [])]
    return result


def require_installed() -> CvRuntimeStatus:
    current = status()
    if current.state != "installed":
        raise UserError(current.reason or "训练运行时不可用", "cv_runtime_missing", 409)
    return current


def find_uv() -> Path:
    candidates = [os.environ.get("YZPT_UV"), shutil.which("uv")]
    bundled = Path(sys.executable).parent / ("uv.exe" if os.name == "nt" else "uv")
    candidates.append(str(bundled))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    raise UserError("未找到 uv，无法安装训练运行时", "cv_runtime_uv_missing", 409)


def runner_environment(cancel_file: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    from ..agent.native import native_environment

    environment = native_environment(extra)
    # torch/getpass need the account name on Windows; the processor count sizes DataLoaders.
    for name in ("USERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"):
        if os.environ.get(name):
            environment[name] = os.environ[name]
    environment["YZPT_CANCEL_FILE"] = str(cancel_file)
    # Downloads are performed by the application service; the runner never reaches the network
    # for weights (YOLO falls back to auto-download otherwise).
    environment["YOLO_OFFLINE"] = "1"
    environment["HF_HUB_OFFLINE"] = "1"
    environment.setdefault("YOLO_CONFIG_DIR", str(runtime_root() / "ultralytics-config"))
    return environment


class RunnerFailure(UserError):
    pass


def supervise(
    argv: list[str],
    directory: Path,
    *,
    cancel,
    on_message: Callable[[dict], None],
    environment: dict[str, str],
    timeout_seconds: float = 86400,
    cwd: Path | None = None,
) -> dict:
    """Run one runner process tree, relaying prefixed messages; return the final result."""
    directory.mkdir(parents=True, exist_ok=True)
    cancel_file = Path(environment["YZPT_CANCEL_FILE"])
    stdout_path, stderr_path = directory / "stdout.log", directory / "stderr.log"
    record = {"argv": argv, "started_at": now(), "state": "running"}
    tree = None
    result: dict | None = None
    failure: dict | None = None
    cancelled = False
    with stdout_path.open("ab") as stdout_log, stderr_path.open("ab") as stderr_log:
        if os.name == "nt":
            from ..agent.native import _WindowsProcessTree

            tree = _WindowsProcessTree()
        flags = 0x00000004 | 0x08000000 if os.name == "nt" else 0
        process = subprocess.Popen(
            argv, cwd=cwd or directory, env=environment, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=stderr_log, shell=False, creationflags=flags,
            start_new_session=os.name != "nt",
        )
        record.update(pid=process.pid, process_created_at=psutil.Process(process.pid).create_time())
        (directory / "process.json").write_text(json.dumps(record, ensure_ascii=False), "utf-8")
        if tree:
            tree.assign_and_resume(process.pid)

        def read() -> None:
            nonlocal result, failure, cancelled
            assert process.stdout is not None
            for raw in process.stdout:
                stdout_log.write(raw)
                stdout_log.flush()
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith(PREFIX):
                    continue
                try:
                    message = json.loads(line[len(PREFIX):])
                except ValueError:
                    continue
                kind = message.get("type")
                if kind == "result":
                    result = message
                elif kind == "error":
                    failure = message
                elif kind == "cancelled":
                    cancelled = True
                else:
                    on_message(message)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout_seconds
        stopped_by = None
        try:
            while process.poll() is None:
                if (cancel is not None and cancel.is_set()) or time.monotonic() >= deadline:
                    stopped_by = "cancel" if cancel is not None and cancel.is_set() else "deadline"
                    cancel_file.touch()
                    try:
                        process.wait(timeout=RUNNER_CANCEL_GRACE)
                    except subprocess.TimeoutExpired:
                        if tree:
                            tree.terminate()
                        else:
                            import signal

                            os.killpg(process.pid, signal.SIGKILL)
                    break
                time.sleep(0.1)
            process.wait(timeout=30)
        finally:
            try:
                if tree:
                    try:
                        # A descendant can outlive the launcher and retain the log pipe.
                        tree.terminate()
                        tree.wait_empty(timeout=RUNNER_TREE_GRACE)
                    except TimeoutError as error:
                        raise UserError("训练运行时进程尚未退出", "cv_runner_cleanup_pending", 409) from error
                    finally:
                        tree.close()
            finally:
                reader.join(timeout=RUNNER_LOG_GRACE)
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
    state = "failed"
    if stopped_by == "cancel" or cancelled:
        state = "cancelled"
    elif stopped_by is None and result and process.returncode == 0:
        state = "succeeded"
    record.update(finished_at=now(), exit_code=process.returncode, state=state)
    (directory / "process.json").write_text(json.dumps(record, ensure_ascii=False), "utf-8")
    if stopped_by == "deadline":
        raise UserError("训练运行时已超过执行期限", "deadline_exceeded")
    if stopped_by == "cancel" or cancelled:
        raise UserError("已取消", "cancelled")
    if failure:
        raise RunnerFailure(f"训练运行时报告错误：{failure.get('message', '')[:300]}",
                            "cv_runner_failed")
    if result is None or process.returncode != 0:
        raise RunnerFailure("训练运行时异常退出，请查看日志", "cv_runner_crashed")
    return result


def run_operation(
    operation: str, request: dict, directory: Path, *, cancel, on_message: Callable[[dict], None],
    timeout_seconds: float = 86400,
) -> dict:
    python = interpreter()
    if not python.is_file():
        raise UserError("训练运行时未安装", "cv_runtime_missing", 409)
    directory.mkdir(parents=True, exist_ok=True)
    request_path = directory / f"{operation}.request.json"
    request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2), "utf-8")
    cancel_file = directory / "cancel.requested"
    cancel_file.unlink(missing_ok=True)
    environment = runner_environment(cancel_file)
    return supervise(
        # -I ignores PYTHONUTF8; -X utf8 keeps paths, logs and tracebacks UTF-8 under isolation.
        [str(python), "-I", "-X", "utf8", str(RUNNER), operation, str(request_path)], directory,
        cancel=cancel, on_message=on_message, environment=environment,
        timeout_seconds=timeout_seconds,
    )


def install(progress: Callable[[float, str], None], cancel, log_directory: Path) -> dict:
    """Create the locked environment with uv, then probe it. Idempotent for the same lock."""
    if not (SPEC / "uv.lock").is_file():
        raise UserError("训练运行时依赖锁文件缺失", "cv_runtime_spec_missing", 409)
    uv = find_uv()
    root = runtime_root()
    root.mkdir(parents=True, exist_ok=True)
    environment = runner_environment(log_directory / "cancel.requested", {
        "UV_PROJECT_ENVIRONMENT": str(root / ".venv"),
        "UV_PYTHON_INSTALL_DIR": str(root / "python"),
        "UV_CACHE_DIR": str(root / "uv-cache"),
        "UV_PYTHON_PREFERENCE": "only-managed",
    })
    environment.pop("YOLO_OFFLINE", None)
    environment.pop("HF_HUB_OFFLINE", None)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "UV_INDEX_URL", "UV_DEFAULT_INDEX"):
        if os.environ.get(name):
            environment[name] = os.environ[name]
    progress(0.05, "安装依赖")
    # Copy the spec so uv never writes into the application resources.
    project = root / "spec"
    project.mkdir(exist_ok=True)
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copyfile(SPEC / name, project / name)
    _run_uv(uv, project, environment, log_directory, cancel)
    progress(0.85, "校验运行时")
    probe = run_operation("probe", {}, log_directory / "probe", cancel=cancel,
                          on_message=lambda _message: None, timeout_seconds=600)
    probe.pop("type", None)
    record = {"lock_sha256": _lock_digest(), "probed_at": now(), "probe": probe}
    (root / "runtime.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf-8")
    progress(1.0, "已安装")
    return record


def _run_uv(uv: Path, project: Path, environment: dict, log_directory: Path, cancel) -> None:
    """uv has no structured protocol; success is its exit code, logs stay in the Job folder."""
    log_directory.mkdir(parents=True, exist_ok=True)
    tree = None
    with (log_directory / "uv.log").open("ab") as log:
        if os.name == "nt":
            from ..agent.native import _WindowsProcessTree

            tree = _WindowsProcessTree()
        flags = 0x00000004 | 0x08000000 if os.name == "nt" else 0
        process = subprocess.Popen(
            [str(uv), "sync", "--frozen", "--no-install-project", "--python", "3.11",
             "--project", str(project)],
            cwd=project, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=flags, start_new_session=os.name != "nt",
        )
        if tree:
            tree.assign_and_resume(process.pid)
        try:
            while process.poll() is None:
                if cancel is not None and cancel.is_set():
                    if tree:
                        tree.terminate()
                    else:
                        process.kill()
                    process.wait(timeout=30)
                    raise UserError("已取消", "cancelled")
                time.sleep(0.2)
        finally:
            if tree:
                tree.close()
    if process.returncode != 0:
        raise UserError("训练运行时安装失败，请查看安装日志", "cv_runtime_install_failed")
