from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from threading import Lock

_dll_directories: list = []
_libraries: list = []
_gpu_probe_lock = Lock()


@lru_cache(maxsize=1)
def initialize_cuda() -> dict:
    """Keep DLL directory handles alive for delayed cuDNN loads in every spawn worker."""
    import onnxruntime as ort

    target = Path(
        os.environ.get(
            "YZPT_CUDA_RUNTIME",
            Path(os.environ.get("LOCALAPPDATA", Path.home())) / "YZPT/runtime/cuda-13",
        )
    )
    directories = sorted({path.parent for path in target.rglob("*.dll")}) if target.exists() else []
    if target.exists() and str(target) not in sys.path:
        sys.path.insert(0, str(target))
    if os.name == "nt":
        directories.append(Path(ort.__file__).parent / "capi")
        for directory in directories:
            _dll_directories.append(os.add_dll_directory(str(directory)))
        os.environ["PATH"] = os.pathsep.join(
            [*[str(directory) for directory in directories], os.environ.get("PATH", "")]
        )
    try:
        if directories:
            ort.preload_dlls(directory="")
        if os.name == "nt":
            capi = Path(ort.__file__).parent / "capi"
            _libraries.append(ctypes.WinDLL(str(capi / "onnxruntime_providers_shared.dll")))
            _libraries.append(ctypes.WinDLL(str(capi / "onnxruntime_providers_cuda.dll")))
            driver = ctypes.WinDLL("nvcuda.dll")
            if driver.cuInit(0) != 0:
                return {"ready": False, "reason": "CUDA 驱动初始化失败"}
        return {
            "ready": "CUDAExecutionProvider" in ort.get_available_providers(),
            "runtime": str(target),
        }
    except (OSError, RuntimeError) as error:
        return {"ready": False, "reason": str(error)}


def _probe_gpu_info() -> dict:
    import onnxruntime as ort

    providers = ort.get_available_providers()
    info = {"available": False, "providers": providers, "device": "CPU", "hardware": None}
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if result.returncode or not result.stdout.strip():
            return info
        name, memory, driver = result.stdout.splitlines()[0].split(",", 2)
        info["hardware"] = {
            "name": name.strip(),
            "memory_mb": int(memory.strip()),
            "driver": driver.strip(),
        }
        if "CUDAExecutionProvider" not in providers:
            return info
        runtime = initialize_cuda()
        if not runtime["ready"]:
            info["reason"] = runtime.get("reason", "CUDA 运行库未就绪")
            return info
        info.update({"available": True, "device": name.strip()})
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return info


def gpu_info() -> dict:
    """Probe in a short-lived process so API health does not retain CUDA libraries."""
    with _gpu_probe_lock:
        return _cached_gpu_info()


@lru_cache(maxsize=1)
def _cached_gpu_info() -> dict:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.runtime"],
            cwd=Path(__file__).parents[1],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if result.returncode == 0:
            return json.loads(result.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        pass
    return {
        "available": False,
        "providers": [],
        "device": "CPU",
        "hardware": None,
        "reason": "CUDA 检测失败",
    }


if __name__ == "__main__":
    print(json.dumps(_probe_gpu_info()))
