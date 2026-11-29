"""Real-time host CPU, memory, GPU, and disk telemetry for the desktop status bar."""

from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import psutil

NVML_SUCCESS = 0
NVML_TEMPERATURE_GPU = 0
NVML_CLOCK_GRAPHICS = 0
NVML_CLOCK_MEM = 2


class _NvmlUtilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _NvmlMemory(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    ]


@lru_cache(maxsize=1)
def cpu_model_name() -> str:
    """Return a clean human-readable CPU brand string, cached for the process lifetime."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                cleaned = " ".join(str(name).split())
                if cleaned:
                    return cleaned
        except OSError:
            pass
    elif sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            cleaned = " ".join(result.stdout.split())
            if result.returncode == 0 and cleaned:
                return cleaned
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            for line in Path("/proc/cpuinfo").read_text("utf-8", errors="ignore").splitlines():
                if line.lower().startswith("model name"):
                    _, _, value = line.partition(":")
                    cleaned = " ".join(value.split())
                    if cleaned:
                        return cleaned
        except OSError:
            pass
    return " ".join((platform.processor() or platform.machine() or "CPU").split())


def _load_nvml_library() -> ctypes.CDLL | None:
    if sys.platform == "darwin":
        return None
    if sys.platform == "win32":
        candidates = [
            "nvml.dll",
            str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation" / "NVSMI" / "nvml.dll"),
            str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvml.dll"),
        ]
        for candidate in candidates:
            try:
                return ctypes.WinDLL(candidate)
            except OSError:
                continue
        return None
    for candidate in ("libnvidia-ml.so.1", "libnvidia-ml.so"):
        try:
            return ctypes.CDLL(candidate)
        except OSError:
            continue
    return None


class _NvmlClient:
    """Thin ctypes binding to NVML for sub-millisecond GPU telemetry without spawning processes."""

    def __init__(self) -> None:
        self._lib: ctypes.CDLL | None = None
        self._initialized = False
        self._failed = False
        self._driver: str | None = None

    def _ensure_init(self) -> bool:
        if self._initialized:
            return True
        if self._failed:
            return False
        lib = _load_nvml_library()
        if lib is None:
            self._failed = True
            return False
        try:
            self._bind(lib)
            if lib.nvmlInit_v2() != NVML_SUCCESS:
                self._failed = True
                return False
            self._lib = lib
            self._initialized = True
            buf = ctypes.create_string_buffer(80)
            if lib.nvmlSystemGetDriverVersion(buf, len(buf)) == NVML_SUCCESS:
                self._driver = buf.value.decode("utf-8", errors="replace").strip() or None
            return True
        except (AttributeError, OSError):
            self._failed = True
            return False

    @staticmethod
    def _bind(lib: ctypes.CDLL) -> None:
        lib.nvmlInit_v2.argtypes = []
        lib.nvmlInit_v2.restype = ctypes.c_int
        lib.nvmlShutdown.argtypes = []
        lib.nvmlShutdown.restype = ctypes.c_int
        lib.nvmlSystemGetDriverVersion.argtypes = [ctypes.c_char_p, ctypes.c_uint]
        lib.nvmlSystemGetDriverVersion.restype = ctypes.c_int
        lib.nvmlDeviceGetCount_v2.argtypes = [ctypes.POINTER(ctypes.c_uint)]
        lib.nvmlDeviceGetCount_v2.restype = ctypes.c_int
        lib.nvmlDeviceGetHandleByIndex_v2.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
        lib.nvmlDeviceGetHandleByIndex_v2.restype = ctypes.c_int
        lib.nvmlDeviceGetName.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint]
        lib.nvmlDeviceGetName.restype = ctypes.c_int
        lib.nvmlDeviceGetUtilizationRates.argtypes = [ctypes.c_void_p, ctypes.POINTER(_NvmlUtilization)]
        lib.nvmlDeviceGetUtilizationRates.restype = ctypes.c_int
        lib.nvmlDeviceGetMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_NvmlMemory)]
        lib.nvmlDeviceGetMemoryInfo.restype = ctypes.c_int
        lib.nvmlDeviceGetTemperature.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_uint)]
        lib.nvmlDeviceGetTemperature.restype = ctypes.c_int
        lib.nvmlDeviceGetPowerUsage.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        lib.nvmlDeviceGetPowerUsage.restype = ctypes.c_int
        lib.nvmlDeviceGetEnforcedPowerLimit.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        lib.nvmlDeviceGetEnforcedPowerLimit.restype = ctypes.c_int
        lib.nvmlDeviceGetClockInfo.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_uint)]
        lib.nvmlDeviceGetClockInfo.restype = ctypes.c_int
        lib.nvmlDeviceGetFanSpeed.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        lib.nvmlDeviceGetFanSpeed.restype = ctypes.c_int

    def sample(self) -> list[dict[str, Any]] | None:
        if not self._ensure_init() or self._lib is None:
            return None
        lib = self._lib
        count = ctypes.c_uint(0)
        if lib.nvmlDeviceGetCount_v2(ctypes.byref(count)) != NVML_SUCCESS:
            return None
        devices: list[dict[str, Any]] = []
        for idx in range(count.value):
            handle = ctypes.c_void_p()
            if lib.nvmlDeviceGetHandleByIndex_v2(idx, ctypes.byref(handle)) != NVML_SUCCESS:
                continue
            name_buf = ctypes.create_string_buffer(96)
            name = (
                name_buf.value.decode("utf-8", errors="replace").strip()
                if lib.nvmlDeviceGetName(handle, name_buf, len(name_buf)) == NVML_SUCCESS
                else f"GPU {idx}"
            )
            util = _NvmlUtilization()
            util_ok = lib.nvmlDeviceGetUtilizationRates(handle, ctypes.byref(util)) == NVML_SUCCESS
            mem = _NvmlMemory()
            mem_ok = lib.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(mem)) == NVML_SUCCESS
            mem_total = int(mem.total) if mem_ok else 0
            mem_used = int(mem.used) if mem_ok else 0
            mem_pct = round((mem_used / mem_total) * 100.0, 1) if mem_total > 0 else 0.0

            temp_val = ctypes.c_uint()
            temp_c = (
                float(temp_val.value)
                if lib.nvmlDeviceGetTemperature(handle, NVML_TEMPERATURE_GPU, ctypes.byref(temp_val)) == NVML_SUCCESS
                else None
            )
            power_val = ctypes.c_uint()
            power_w = (
                round(power_val.value / 1000.0, 1)
                if lib.nvmlDeviceGetPowerUsage(handle, ctypes.byref(power_val)) == NVML_SUCCESS
                else None
            )
            limit_val = ctypes.c_uint()
            power_limit_w = (
                round(limit_val.value / 1000.0, 1)
                if lib.nvmlDeviceGetEnforcedPowerLimit(handle, ctypes.byref(limit_val)) == NVML_SUCCESS
                and limit_val.value > 0
                else None
            )
            clk_val = ctypes.c_uint()
            clock_mhz = (
                int(clk_val.value)
                if lib.nvmlDeviceGetClockInfo(handle, NVML_CLOCK_GRAPHICS, ctypes.byref(clk_val)) == NVML_SUCCESS
                else None
            )
            mclk_val = ctypes.c_uint()
            memory_clock_mhz = (
                int(mclk_val.value)
                if lib.nvmlDeviceGetClockInfo(handle, NVML_CLOCK_MEM, ctypes.byref(mclk_val)) == NVML_SUCCESS
                else None
            )
            fan_val = ctypes.c_uint()
            fan_percent = (
                float(fan_val.value)
                if lib.nvmlDeviceGetFanSpeed(handle, ctypes.byref(fan_val)) == NVML_SUCCESS
                else None
            )
            devices.append(
                {
                    "index": idx,
                    "name": name,
                    "driver": self._driver,
                    "utilization_percent": round(float(util.gpu), 1) if util_ok else 0.0,
                    "memory_utilization_percent": round(float(util.memory), 1) if util_ok else None,
                    "memory_used_bytes": mem_used,
                    "memory_total_bytes": mem_total,
                    "memory_percent": mem_pct,
                    "temperature_c": temp_c,
                    "power_w": power_w,
                    "power_limit_w": power_limit_w,
                    "clock_mhz": clock_mhz,
                    "memory_clock_mhz": memory_clock_mhz,
                    "fan_percent": fan_percent,
                }
            )
        return devices

    def close(self) -> None:
        if self._initialized and self._lib is not None:
            try:
                self._lib.nvmlShutdown()
            except OSError:
                pass
        self._initialized = False
        self._lib = None


def _parse_optional_float(raw: str) -> float | None:
    text = raw.strip()
    if not text or text.upper() in {"N/A", "[N/A]", "[NOT SUPPORTED]"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_optional_int(raw: str) -> int | None:
    value = _parse_optional_float(raw)
    return int(round(value)) if value is not None else None


class SystemTelemetrySampler:
    """Stateful sampler producing CPU, memory, GPU, and disk telemetry snapshots."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._nvml = _NvmlClient()
        self._smi_unavailable = sys.platform == "darwin"
        self._process = psutil.Process()
        self._child_cache: dict[int, psutil.Process] = {}
        self._last_disk_io: tuple[float, int, int] | None = None
        # Prime baseline deltas so the very first API call reflects real activity.
        try:
            psutil.cpu_percent(interval=None, percpu=True)
        except Exception:
            pass
        try:
            self._process.cpu_percent(interval=None)
        except Exception:
            pass
        self._prime_disk_io()

    def _prime_disk_io(self) -> None:
        try:
            io = psutil.disk_io_counters()
            if io is not None:
                self._last_disk_io = (time.monotonic(), io.read_bytes, io.write_bytes)
        except Exception:
            self._last_disk_io = None

    def _sample_app_usage(self, logical_cores: int) -> tuple[float, int]:
        rss = 0
        cpu_sum = 0.0
        alive_pids: set[int] = set()
        try:
            rss += int(self._process.memory_info().rss)
            cpu_sum += float(self._process.cpu_percent(interval=None))
            children = self._process.children(recursive=True)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            children = []
        for child in children:
            pid = child.pid
            alive_pids.add(pid)
            tracked = self._child_cache.get(pid)
            if tracked is None:
                self._child_cache[pid] = child
                tracked = child
                try:
                    tracked.cpu_percent(interval=None)
                except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                    continue
            try:
                rss += int(tracked.memory_info().rss)
                cpu_sum += float(tracked.cpu_percent(interval=None))
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        for stale in set(self._child_cache) - alive_pids:
            self._child_cache.pop(stale, None)
        normalized_cpu = min(100.0, max(0.0, cpu_sum / max(1, logical_cores)))
        return round(normalized_cpu, 1), rss

    def _sample_nvidia_smi(self) -> list[dict[str, Any]]:
        if self._smi_unavailable:
            return []
        try:
            result = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=index,name,driver_version,utilization.gpu,utilization.memory,"
                    "memory.used,memory.total,temperature.gpu,power.draw,power.limit,"
                    "clocks.current.graphics,clocks.current.memory,fan.speed",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=1.5,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                check=False,
            )
        except FileNotFoundError:
            self._smi_unavailable = True
            return []
        except (OSError, subprocess.TimeoutExpired):
            return []
        if result.returncode != 0 or not result.stdout.strip():
            return []
        devices: list[dict[str, Any]] = []
        for line in result.stdout.strip().splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) < 13:
                continue
            used_mb = _parse_optional_float(parts[5]) or 0.0
            total_mb = _parse_optional_float(parts[6]) or 0.0
            used_bytes = int(used_mb * 1024 * 1024)
            total_bytes = int(total_mb * 1024 * 1024)
            mem_pct = round((used_mb / total_mb) * 100.0, 1) if total_mb > 0 else 0.0
            devices.append(
                {
                    "index": _parse_optional_int(parts[0]) or len(devices),
                    "name": parts[1] or f"GPU {len(devices)}",
                    "driver": parts[2] or None,
                    "utilization_percent": round(_parse_optional_float(parts[3]) or 0.0, 1),
                    "memory_utilization_percent": _parse_optional_float(parts[4]),
                    "memory_used_bytes": used_bytes,
                    "memory_total_bytes": total_bytes,
                    "memory_percent": mem_pct,
                    "temperature_c": _parse_optional_float(parts[7]),
                    "power_w": _parse_optional_float(parts[8]),
                    "power_limit_w": _parse_optional_float(parts[9]),
                    "clock_mhz": _parse_optional_int(parts[10]),
                    "memory_clock_mhz": _parse_optional_int(parts[11]),
                    "fan_percent": _parse_optional_float(parts[12]),
                }
            )
        return devices

    def _sample_gpus(self) -> tuple[list[dict[str, Any]], str]:
        nvml_devices = self._nvml.sample()
        if nvml_devices is not None:
            return nvml_devices, "nvml"
        smi_devices = self._sample_nvidia_smi()
        if smi_devices:
            return smi_devices, "nvidia-smi"
        return [], "none"

    def _sample_disk(self, workspace_path: Path | None) -> dict[str, Any]:
        read_rate = 0.0
        write_rate = 0.0
        now_mono = time.monotonic()
        try:
            io = psutil.disk_io_counters()
            if io is not None:
                if self._last_disk_io is not None:
                    prev_time, prev_read, prev_write = self._last_disk_io
                    dt = now_mono - prev_time
                    if dt > 0.05:
                        read_rate = max(0.0, (io.read_bytes - prev_read) / dt)
                        write_rate = max(0.0, (io.write_bytes - prev_write) / dt)
                self._last_disk_io = (now_mono, io.read_bytes, io.write_bytes)
        except Exception:
            pass
        target = workspace_path if workspace_path and workspace_path.exists() else Path.home()
        mount_label = target.drive or target.anchor or "/"
        try:
            usage = psutil.disk_usage(str(target))
            used = int(usage.used)
            total = int(usage.total)
            percent = round(float(usage.percent), 1)
        except OSError:
            used = 0
            total = 0
            percent = 0.0
        return {
            "read_bytes_per_sec": round(read_rate, 1),
            "write_bytes_per_sec": round(write_rate, 1),
            "used_bytes": used,
            "total_bytes": total,
            "percent": percent,
            "mount": mount_label,
        }

    def sample(self, workspace_path: Path | None = None, *, cuda_available: bool = False) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            per_core_raw = psutil.cpu_percent(interval=None, percpu=True)
            per_core = [round(float(value), 1) for value in per_core_raw]
            cpu_percent = round(sum(per_core) / len(per_core), 1) if per_core else 0.0
            logical = psutil.cpu_count(logical=True) or len(per_core) or 1
            physical = psutil.cpu_count(logical=False) or logical
            freq_mhz: float | None = None
            freq_max_mhz: float | None = None
            try:
                freq = psutil.cpu_freq()
                if freq is not None:
                    if freq.current and freq.current > 0:
                        freq_mhz = round(float(freq.current), 1)
                    if freq.max and freq.max > 0:
                        freq_max_mhz = round(float(freq.max), 1)
            except Exception:
                pass
            app_cpu_percent, app_rss_bytes = self._sample_app_usage(logical)

            vm = psutil.virtual_memory()
            swap = psutil.swap_memory()
            gpus, gpu_provider = self._sample_gpus()
            disk = self._sample_disk(workspace_path)
            try:
                uptime = max(0.0, now - float(psutil.boot_time()))
            except Exception:
                uptime = 0.0

            return {
                "timestamp": round(now, 3),
                "uptime_seconds": round(uptime, 1),
                "cpu": {
                    "model": cpu_model_name(),
                    "percent": cpu_percent,
                    "per_core": per_core,
                    "physical_cores": int(physical),
                    "logical_cores": int(logical),
                    "freq_mhz": freq_mhz,
                    "freq_max_mhz": freq_max_mhz,
                    "app_percent": app_cpu_percent,
                },
                "memory": {
                    "percent": round(float(vm.percent), 1),
                    "used_bytes": int(vm.used),
                    "available_bytes": int(vm.available),
                    "total_bytes": int(vm.total),
                    "swap_percent": round(float(swap.percent), 1),
                    "swap_used_bytes": int(swap.used),
                    "swap_total_bytes": int(swap.total),
                    "app_rss_bytes": app_rss_bytes,
                },
                "gpus": gpus,
                "gpu_provider": gpu_provider,
                "cuda_available": bool(cuda_available),
                "disk": disk,
            }

    def close(self) -> None:
        with self._lock:
            self._nvml.close()
