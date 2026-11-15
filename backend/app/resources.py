from __future__ import annotations

import os

import psutil

from .core import UserError


def memory() -> dict[str, int]:
    current = psutil.virtual_memory()
    return {"total_mb": current.total // 1024**2, "available_mb": current.available // 1024**2}


def validate_job_settings(jobs: dict, total_mb: int) -> None:
    value = jobs.get("gdal_cache_mb")
    if jobs.get("gdal_cache_mode", "auto") == "manual" or value is not None:
        if type(value) is not int or not 128 <= value <= total_mb // 2:
            raise UserError("缓存大小超出范围", "invalid_cache_size")


def job_cache_budget(settings: dict, cpu_slots: int) -> dict:
    if cpu_slots < 1:
        raise ValueError("cpu_slots must be positive")
    current = memory()
    upper = max(256, min(2048, current["total_mb"] * 0.10))
    auto = int(min(upper, max(256, current["available_mb"] * 0.15 / cpu_slots)) // 64) * 64
    jobs = settings.get("jobs") or {}
    mode = jobs.get("gdal_cache_mode", "auto")
    override = os.environ.get("YZPT_JOB_GDAL_CACHE")
    if override is not None:
        try:
            value = int(override)
            if value < 1:
                raise ValueError()
        except ValueError as error:
            raise UserError("缓存环境变量无效", "invalid_cache_override") from error
    elif mode == "manual" and type(jobs.get("gdal_cache_mb")) is int:
        # Settings are validated on save; clamp here so a value saved on a machine
        # with more memory never makes every job fail.
        value = min(max(jobs["gdal_cache_mb"], 128), max(128, current["total_mb"] // 2))
    else:
        value = auto
    return {
        "mode": mode,
        "mb": value,
        "auto_mb": auto,
        **current,
        "env_override": override is not None,
    }
