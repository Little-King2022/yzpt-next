from __future__ import annotations

import json
import os
import re
import secrets
import stat
import threading
import time
from datetime import datetime, timezone
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any
from urllib.parse import quote

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)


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
        self.source_paths: set[Path] = set()

    def grant(self, path: str) -> None:
        self.paths.add(Path(path).resolve())

    def grant_source(self, path: str) -> Path:
        """Grant one existing directory for read-only domain ingestion."""
        candidate = Path(path)
        try:
            info = candidate.lstat()
            resolved = candidate.resolve(strict=True)
        except OSError as error:
            raise UserError("数据源目录不存在", "source_path_missing", 404) from error
        if not resolved.is_dir():
            raise UserError("数据源路径必须是文件夹", "source_path_not_directory", 422)
        if candidate.is_symlink() or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
            raise UserError("数据源目录不能是链接", "source_path_link", 422)
        self.source_paths.add(resolved)
        return resolved

    def selected(self, path: str) -> Path:
        resolved = Path(path).resolve()
        if resolved not in self.paths:
            raise UserError("请通过文件对话框选择路径", "path_not_granted", 403)
        return resolved

    def selected_source(self, path: str) -> Path:
        resolved = Path(path).resolve()
        if resolved not in self.paths and resolved not in self.source_paths:
            raise UserError("请选择数据源文件夹或在消息中粘贴完整路径", "source_path_not_granted", 403)
        if not resolved.is_dir():
            raise UserError("数据源目录不存在", "source_path_missing", 404)
        return resolved


_QUOTED_PATH = re.compile(r"[\"'“‘](.*?)[\"'”’]")
_WINDOWS_PATH = re.compile(r"(?i)(?:[a-z]:[\\/]|\\\\)[^\r\n\"<>|?*]+")
_POSIX_PATH = re.compile(r"(?<![\w:])/(?:[^\s\r\n\"'<>|?*]+)")
_PATH_END = " \t.,;:!?。，；：！？、)]}）】》"
_PATH_BOUNDARIES = "\t\r\n,;!?。，；！？、)]}）】》"


def explicit_source_directories(text: str, limit: int = 8) -> list[Path]:
    """Find existing absolute directories explicitly present in one user message.

    Tool arguments never call this helper, so a model cannot authorize a guessed path.
    """
    raw = [match.group(1) for match in _QUOTED_PATH.finditer(text)]
    raw += [match.group(0) for match in _WINDOWS_PATH.finditer(text)]
    if os.name != "nt":
        raw += [match.group(0) for match in _POSIX_PATH.finditer(text)]
    found: list[Path] = []
    seen: set[Path] = set()
    for value in raw:
        candidate = value.rstrip(_PATH_END)
        attempts = [candidate]
        attempts.extend(
            candidate[:index].rstrip(_PATH_END)
            for index, char in reversed(list(enumerate(candidate)))
            if char in _PATH_BOUNDARIES and candidate[:index].rstrip(_PATH_END)
        )
        while " " in candidate:
            candidate = candidate.rsplit(" ", 1)[0].rstrip(_PATH_END)
            attempts.append(candidate)
        for attempt in attempts:
            path = Path(attempt)
            if not path.is_absolute():
                continue
            try:
                info = path.lstat()
                resolved = path.resolve(strict=True)
            except OSError:
                continue
            if (not resolved.is_dir() or path.is_symlink()
                    or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT):
                continue
            if resolved not in seen:
                found.append(resolved)
                seen.add(resolved)
            break
        if len(found) >= limit:
            break
    return found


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
