from __future__ import annotations

import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any
from urllib.parse import quote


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


def inside(root: Path, reference: str) -> Path:
    """Resolve portable workspace references and native absolute paths within the root."""
    root = root.resolve()
    path = Path(reference)
    if not path.is_absolute():
        # Legacy Windows records used backslashes for workspace-relative references.
        # A drive, UNC share or root-relative Windows path is never a relative reference.
        if PureWindowsPath(reference).anchor:
            raise UserError("文件路径超出工作区", "unsafe_path", 403)
        if os.name != "nt" and "\\" in reference and not os.path.lexists(root / path):
            path = Path(reference.replace("\\", "/"))
    try:
        result = (root / path).resolve()
    except (OSError, RuntimeError, ValueError) as error:
        raise UserError("文件路径无效或不可访问", "invalid_path") from error
    root_depth = len(root.parts)
    if len(result.parts) >= root_depth:
        prefix = Path(*result.parts[:root_depth])
        if prefix.parts == root.parts:
            return result
        # Filesystem identity handles case and Unicode aliases without assuming either
        # platform or this particular volume uses case-insensitive lookups.
        if same_file(prefix, root):
            return root.joinpath(*result.parts[root_depth:])
    raise UserError("文件路径超出工作区", "unsafe_path", 403)


def same_file(left: Path, right: Path) -> bool:
    try:
        return left.samefile(right)
    except OSError:
        return False


def sqlite_file_uri(database: PurePath) -> str:
    path = (database if database.is_absolute() else Path(database).absolute()).as_posix()
    # SQLite accepts an empty URI authority. Keep a UNC server in the path.
    prefix = "file://" if path.startswith("//") else "file:"
    return prefix + quote(path, safe="/:")


def sqlite_readonly_uri(database: PurePath, *, immutable: bool = False) -> str:
    flags = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    return sqlite_file_uri(database) + flags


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
