# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def uid() -> str:
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    result = ""
    for _ in range(26):
        result = alphabet[value & 31] + result
        value >>= 5
    return result


class UserError(Exception):
    def __init__(self, title: str, code: str = "invalid", status: int = 400):
        self.title, self.code, self.status = title, code, status
        super().__init__(title)


class Access:
    def __init__(self) -> None:
        self.paths: set[Path] = set()

    def grant(self, path: str) -> None:
        self.paths.add(Path(path).resolve())

    def selected(self, path: str) -> Path:
        resolved = Path(path).resolve()
        if resolved not in self.paths:
            raise UserError("请通过文件对话框选择路径", "path_not_granted", 403)
        return resolved


def inside(root: Path, relative: str) -> Path:
    result = (root / relative).resolve()
    if not result.is_relative_to(root.resolve()):
        raise UserError("文件路径超出工作区", "unsafe_path", 403)
    return result


def merge_params(*layers: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    sources: dict[str, str] = {}

    def merge(target: dict, incoming: dict, source: str, prefix: str = "") -> None:
        for key, value in incoming.items():
            name = f"{prefix}{key}"
            if isinstance(value, dict):
                if not isinstance(target.get(key), dict):
                    target[key] = {}
                sources.pop(name, None)
                merge(target[key], value, source, name + ".")
            else:
                for old in list(sources):
                    if old == name or old.startswith(name + "."):
                        sources.pop(old)
                target[key] = value
                sources[name] = source

    for source, params in layers:
        merge(values, params, source)
    return {"values": values, "sources": sources}


class Settings:
    def __init__(self, directory: Path | None = None):
        self.lock = threading.RLock()
        self.directory = directory or Path(os.getenv("YZPT_CONFIG", Path.home() / ".yzpt"))
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "settings.json"

    def read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"recent": [], "theme": "light", "layout": None}

    def write(self, update: dict) -> dict:
        with self.lock:
            data = self.read() | update
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)
            return data
