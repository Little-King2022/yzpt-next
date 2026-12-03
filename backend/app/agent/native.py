"""Native execution with durable logs and owned process trees, without OS isolation."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Literal

import psutil
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core import UserError, now, uid

_ENVIRONMENT_NAMES = {
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "USERNAME",
    "USER",
    "LOGNAME",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "APPDATA",
    "PROGRAMDATA",
    "COMSPEC",
    "PATHEXT",
    "PATH",
    "CUDA_PATH",
    "YZPT_CUDA_RUNTIME",
    "GDAL_DATA",
    "PROJ_DATA",
    "GDAL_CACHEMAX",
}


class NativeExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    language: Literal["python", "powershell", "command"] = "python"
    script: str | None = None
    argv: list[str] = Field(default_factory=list)
    cwd: str | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=30, gt=0, le=86400)
    output_limit_bytes: int = Field(default=8192, ge=256, le=65536)
    parent_run_id: str | None = None
    job_id: str | None = None

    @model_validator(mode="after")
    def check_command(self) -> NativeExecutionRequest:
        if self.language == "command":
            if not self.argv or not Path(self.argv[0]).is_absolute() or self.script is not None:
                raise ValueError("原生命令须使用绝对路径及参数数组")
            if Path(self.argv[0]).suffix.lower() in {".bat", ".cmd"}:
                raise ValueError("批处理文件须通过显式命令解释器执行")
        elif self.script is None:
            raise ValueError("缺少执行脚本")
        for name in self.environment:
            if re.search(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", name, re.IGNORECASE):
                raise ValueError("原生执行环境不能包含模型凭据")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise ValueError("环境变量名称无效")
        return self


class NativeLog(BaseModel):
    path: str
    bytes: int
    preview: str
    truncated: bool
    encoding: str = "utf-8"
    decoding_errors: bool = False
    sha256: str


class NativeExecutionResult(BaseModel):
    execution_id: str
    run_id: str
    parent_run_id: str | None = None
    job_id: str | None = None
    state: Literal["running", "succeeded", "failed", "cancelled", "timed_out", "interrupted"]
    interpreter: str
    interpreter_version: str | None = None
    argv: list[str]
    cwd: str
    environment_names: list[str]
    timeout_seconds: float
    started_at: str
    finished_at: str | None = None
    pid: int | None = None
    process_created_at: float | None = None
    exit_code: int | None = None
    script_ref: str | None = None
    script_sha256: str | None = None
    manifest_ref: str
    stdout: NativeLog | None = None
    stderr: NativeLog | None = None
    error: str | None = None


class _BasicLimit(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _BasicAccounting(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint64)
        for name in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )
    ]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimit),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _WindowsProcessTree:
    """Assign the suspended process before it can create unowned descendants."""

    def __init__(self) -> None:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "CreateJobObjectW": ([ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
            "SetInformationJobObject": (
                [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD],
                wintypes.BOOL,
            ),
            "QueryInformationJobObject": (
                [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                 ctypes.POINTER(wintypes.DWORD)],
                wintypes.BOOL,
            ),
            "AssignProcessToJobObject": ([wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
            "OpenProcess": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            "OpenThread": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            "ResumeThread": ([wintypes.HANDLE], wintypes.DWORD),
            "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
            "TerminateJobObject": ([wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(kernel, name)
            function.argtypes, function.restype = arguments, result
        self.kernel = kernel
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimit()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(
            self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def assign_and_resume(self, pid: int) -> None:
        process = self.kernel.OpenProcess(0x0101, False, pid)  # SET_QUOTA | TERMINATE
        if not process:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not self.kernel.AssignProcessToJobObject(self.handle, process):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self.kernel.CloseHandle(process)
        # CREATE_SUSPENDED has only its initial thread at this point.
        for thread in psutil.Process(pid).threads():
            handle = self.kernel.OpenThread(0x0002, False, thread.id)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if self.kernel.ResumeThread(handle) == 0xFFFFFFFF:
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                self.kernel.CloseHandle(handle)

    def terminate(self) -> None:
        if self.handle and not self.kernel.TerminateJobObject(self.handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())

    def wait_empty(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        accounting = _BasicAccounting()
        while self.handle:
            # JobObjectBasicAccountingInformation covers the entire owned tree.
            if not self.kernel.QueryInformationJobObject(
                self.handle, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            if not accounting.ActiveProcesses:
                return
            if time.monotonic() >= deadline:
                raise TimeoutError("Windows Job Object still has active processes")
            time.sleep(0.025)

    def close(self) -> None:
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def discover_powershell() -> Path:
    selected = shutil.which("pwsh")
    if selected:
        return Path(selected).resolve()
    system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    selected_path = Path(system_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if selected_path.is_file():
        return selected_path.resolve()
    raise UserError("未找到 PowerShell", "native_powershell_unavailable")


def native_environment(extra: dict[str, str] | None = None) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if key.upper() in _ENVIRONMENT_NAMES
    }
    environment.update(extra or {})
    environment.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    return environment


class NativeExecutor:
    """The caller must submit known long computations as a persistent Job first."""

    def __init__(self, workspace_root: Path, powershell_path: Path | None = None):
        self.root = workspace_root.resolve()
        self.powershell_path = powershell_path

    def _reference(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _log(self, path: Path, limit: int) -> NativeLog:
        size = path.stat().st_size
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
            stream.seek(0)
            raw = stream.read(limit if size <= limit else limit // 2)
            if size > limit:
                stream.seek(-limit // 2, 2)
                raw += b"\n...\n" + stream.read(limit // 2)
        preview = raw.decode("utf-8", errors="replace")
        return NativeLog(
            path=self._reference(path),
            bytes=size,
            preview=preview,
            truncated=size > limit,
            decoding_errors="\ufffd" in preview,
            sha256=digest.hexdigest(),
        )

    def execute(
        self, request: NativeExecutionRequest, cancel: threading.Event | None = None
    ) -> NativeExecutionResult:
        cancel = cancel or threading.Event()
        execution_id = uid()
        directory = (self.root / "results" / "agent" / request.run_id / execution_id).resolve()
        if not directory.is_relative_to(self.root):
            raise UserError("执行记录路径超出工作区", "unsafe_path", 403)
        directory.mkdir(parents=True, exist_ok=False)
        cwd = Path(request.cwd).resolve() if request.cwd else directory
        environment = native_environment(request.environment)
        environment["YZPT_CANCEL_FILE"] = str(directory / "cancel.requested")
        script_path: Path | None = None
        manifest = directory / "execution.json"
        interpreter = (
            # The venv launcher may be a symlink to the base Python (e.g. uv on macOS).
            str(Path(sys.executable).absolute())
            if request.language == "python"
            else (request.argv[0] if request.language == "command" else "powershell")
        )
        result = NativeExecutionResult(
            execution_id=execution_id,
            run_id=request.run_id,
            parent_run_id=request.parent_run_id,
            job_id=request.job_id,
            state="running",
            interpreter=interpreter,
            argv=[],
            cwd=str(cwd),
            environment_names=sorted(environment),
            timeout_seconds=request.timeout_seconds,
            started_at=now(),
            manifest_ref=self._reference(manifest),
        )

        def save() -> None:
            temporary = manifest.with_suffix(".tmp")
            temporary.write_text(result.model_dump_json(indent=2), encoding="utf-8")
            temporary.replace(manifest)

        save()
        process: subprocess.Popen | None = None
        tree: _WindowsProcessTree | None = None
        stdout, stderr = directory / "stdout.log", directory / "stderr.log"
        try:
            with stdout.open("wb") as output, stderr.open("wb") as errors:
                if not cwd.is_dir():
                    raise UserError("执行工作目录不存在", "native_cwd_missing")
                if request.language == "python":
                    script_path = directory / "script.py"
                    script_path.write_text(request.script or "", encoding="utf-8")
                    argv = [interpreter, str(script_path), *request.argv]
                    result.interpreter_version = platform.python_version()
                elif request.language == "powershell":
                    script_path = directory / "script.ps1"
                    script_path.write_text(request.script or "", encoding="utf-8-sig")
                    wrapper = directory / "runner.ps1"
                    wrapper.write_text(
                        "$ErrorActionPreference = 'Stop'\n"
                        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
                        "$OutputEncoding = [Console]::OutputEncoding\n"
                        "$PSVersionTable.PSVersion.ToString() | Set-Content "
                        "-LiteralPath $env:YZPT_NATIVE_VERSION_FILE -Encoding UTF8\n"
                        "$target = $args[0]\n"
                        "$scriptArgs = @($args | Select-Object -Skip 1)\n"
                        "& $target @scriptArgs\n"
                        "if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }\n",
                        encoding="utf-8-sig",
                    )
                    shell = self.powershell_path or discover_powershell()
                    if not shell.is_absolute() or not shell.is_file():
                        raise UserError("PowerShell 路径无效", "native_powershell_unavailable")
                    environment["YZPT_NATIVE_VERSION_FILE"] = str(directory / "version.txt")
                    argv = [
                        str(shell),
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(wrapper),
                        str(script_path),
                        *request.argv,
                    ]
                else:
                    argv = request.argv
                result.interpreter = argv[0]
                result.argv = argv
                result.environment_names = sorted(environment)
                if script_path:
                    result.script_ref = self._reference(script_path)
                    result.script_sha256 = hashlib.sha256(script_path.read_bytes()).hexdigest()
                save()
                if cancel.is_set():
                    result.state = "cancelled"
                else:
                    if os.name == "nt":
                        tree = _WindowsProcessTree()
                    flags = 0x00000004 | 0x08000000 if os.name == "nt" else 0
                    process = subprocess.Popen(
                        argv,
                        cwd=cwd,
                        env=environment,
                        stdin=subprocess.DEVNULL,
                        stdout=output,
                        stderr=errors,
                        shell=False,
                        creationflags=flags,
                        start_new_session=os.name != "nt",
                    )
                    result.pid = process.pid
                    result.process_created_at = psutil.Process(process.pid).create_time()
                    save()
                    if tree:
                        tree.assign_and_resume(process.pid)
                    deadline = time.monotonic() + request.timeout_seconds
                    while process.poll() is None:
                        if cancel.is_set() or time.monotonic() >= deadline:
                            result.state = "cancelled" if cancel.is_set() else "timed_out"
                            (directory / "cancel.requested").touch()
                            try:
                                process.wait(timeout=0.2)
                            except subprocess.TimeoutExpired:
                                if tree:
                                    tree.terminate()
                                else:
                                    os.killpg(process.pid, signal.SIGKILL)
                            break
                        cancel.wait(0.025)
                    result.exit_code = process.wait(timeout=5)
                    if result.state == "running":
                        result.state = "succeeded" if result.exit_code == 0 else "failed"
        except (OSError, psutil.Error, subprocess.SubprocessError, UserError) as error:
            result.state = "failed"
            result.error = f"原生命令执行失败：{error}"
        finally:
            if tree:
                tree.close()  # Also terminates descendants after a normally exiting parent.
            elif process is not None and os.name != "nt":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            if process is not None:
                result.exit_code = process.returncode
            result.finished_at = now()
            version_file = directory / "version.txt"
            if version_file.exists():
                result.interpreter_version = version_file.read_text(encoding="utf-8-sig").strip()
            result.stdout = self._log(stdout, request.output_limit_bytes)
            result.stderr = self._log(stderr, request.output_limit_bytes)
            save()
        return result

    async def execute_async(
        self, request: NativeExecutionRequest, cancel: threading.Event | None = None
    ) -> NativeExecutionResult:
        signal_event = cancel or threading.Event()
        task = asyncio.create_task(asyncio.to_thread(self.execute, request, signal_event))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            signal_event.set()
            await asyncio.shield(task)
            raise
