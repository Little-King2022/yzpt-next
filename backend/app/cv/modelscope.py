"""Public ModelScope downloads into an isolated, commit-addressed cache."""

from __future__ import annotations

import hashlib
import json
import re
import time
from contextlib import contextmanager
from http.client import HTTPException, HTTPResponse
from pathlib import Path, PureWindowsPath
from typing import Callable, Iterator
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from filelock import FileLock, Timeout

from ..core import UserError
from .hub import CancelSignal, HubFile, check_cancel, download_required, file_sha256

ENDPOINT = "https://modelscope.cn/api/v1/models"
COMMIT = re.compile(r"[0-9a-f]{40}", re.IGNORECASE | re.ASCII)
SHA256 = re.compile(r"[0-9a-f]{64}", re.IGNORECASE | re.ASCII)
CHUNK_SIZE = 1024 * 1024


def _unavailable() -> UserError:
    return UserError("无法从 ModelScope 取得模型文件，请检查网络后重试", "hub_unavailable", 502)


def _missing() -> UserError:
    return UserError("ModelScope 上没有找到该模型文件或版本", "hub_not_found", 404)


@contextmanager
def _request(url: str, *, offset: int = 0) -> Iterator[HTTPResponse]:
    # Signed CDN redirects and request exceptions stay inside the transport.
    request = Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            raise _missing() from None
        if error.code in (401, 403):
            raise UserError("ModelScope 拒绝访问该模型文件", "hub_gated", 403) from None
        raise _unavailable() from None
    except (OSError, HTTPException):
        raise _unavailable() from None
    with response:
        yield response


def _metadata(url: str, **params: str) -> dict:
    with _request(f"{url}?{urlencode(params)}") as response:
        try:
            payload = json.load(response)
            data = payload["Data"]
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            raise _unavailable() from None
        if payload.get("Success") is not True or not isinstance(data, dict):
            raise _unavailable()
        return data


def _resolve_commit(base: str, revision: str | None) -> str:
    ref = revision or "master"
    if COMMIT.fullmatch(ref):
        return ref.lower()
    commits = _metadata(f"{base}/commits", Ref=ref, PageNumber="1", PageSize="1").get("Commit")
    if not commits:
        raise _missing()
    if not isinstance(commits, list) or not isinstance(commits[0], dict):
        raise _unavailable()
    pinned = commits[0].get("Id")
    if not isinstance(pinned, str) or not COMMIT.fullmatch(pinned):
        raise _unavailable()
    return pinned.lower()


def _file_metadata(base: str, pinned: str, filename: str) -> tuple[int, str]:
    files = _metadata(f"{base}/repo/files", Revision=pinned, Recursive="true").get("Files")
    if not isinstance(files, list):
        raise _unavailable()
    for entry in files:
        if not isinstance(entry, dict) or entry.get("Path") != filename or entry.get("Type") == "tree":
            continue
        size, digest = entry.get("Size"), entry.get("Sha256")
        if type(size) is not int or size < 0 or not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise UserError("ModelScope 未提供有效的文件大小或 SHA-256 校验值", "hub_metadata_invalid", 502)
        return size, digest.lower()
    raise _missing()


@contextmanager
def _cache_lock(path: Path, cancel: CancelSignal | None) -> Iterator[None]:
    lock = FileLock(path)
    while True:
        check_cancel(cancel)
        try:
            lock.acquire(timeout=0.25)
        except Timeout:
            continue
        break
    try:
        yield
    finally:
        lock.release()


def _stream(url: str, part: Path, size: int, offset: int, filename: str,
            progress: Callable[[float, str], None], cancel: CancelSignal | None) -> None:
    with _request(url, offset=offset) as response:
        content_range = response.headers.get("Content-Range")
        if content_range is not None or response.status == 206:
            # ModelScope can return HTTP 200 for a range on files stored directly in Git.
            if content_range != f"bytes {offset}-{size - 1}/{size}":
                raise UserError("ModelScope 返回的续传范围不一致，请重试", "hub_unavailable", 502)
        else:
            offset = 0
        message = f"下载 {filename}"
        progress(offset / max(1, size) * 0.99, message)
        last_update = time.monotonic()
        with part.open("ab" if offset else "wb") as stream:
            while True:
                check_cancel(cancel)
                try:
                    chunk = response.read1(CHUNK_SIZE)
                except (OSError, HTTPException):
                    raise _unavailable() from None
                if not chunk:
                    break
                offset += len(chunk)
                if offset > size:
                    raise UserError("ModelScope 下载内容超过预期大小", "hub_hash_mismatch", 409)
                stream.write(chunk)
                now = time.monotonic()
                if now - last_update >= 0.25:
                    progress(offset / max(1, size) * 0.99, message)
                    last_update = now
        if offset != size:
            raise _unavailable()


def snapshot_directory(cache: Path, repo_id: str) -> Path:
    return cache / "modelscope" / repo_id / "snapshots"


def download(cache: Path, repo_id: str, filename: str, revision: str | None,
             progress: Callable[[float, str], None], cancel: CancelSignal | None, *,
             cached_only: bool = False) -> HubFile:
    parts = filename.split("/")
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo_id)
            or any(part in {"", ".", ".."} or part.endswith((".", " "))
                   or PureWindowsPath(part).is_reserved()
                   or re.search(r'[\\:*?"<>|\x00-\x1f]', part)
                   for part in repo_id.split("/") + parts)):
        raise UserError("模型仓库或文件路径无效", "hub_invalid_path")

    base = f"{ENDPOINT}/{repo_id}"
    check_cancel(cancel)
    pinned = _resolve_commit(base, revision)
    check_cancel(cancel)
    size, expected = _file_metadata(base, pinned, filename)
    snapshots = snapshot_directory(cache, repo_id)
    target = snapshots / pinned / Path(*parts)
    result = HubFile(repo_id=repo_id, filename=filename, revision=pinned, sha256=expected,
                     size_bytes=size, path=str(target), source="modelscope")

    def verified() -> bool:
        return target.is_file() and target.stat().st_size == size and file_sha256(target, cancel) == expected

    if cached_only:
        if not verified():
            raise download_required()
        check_cancel(cancel)
        return result

    staging = snapshots.parent / "partial" / pinned
    key = hashlib.sha256(filename.casefold().encode("utf-8")).hexdigest()
    part = staging / f"{key}.part"
    query = urlencode({"Revision": pinned, "FilePath": filename})
    try:
        staging.mkdir(parents=True, exist_ok=True)
        with _cache_lock(staging / f"{key}.lock", cancel):
            if not verified():
                offset = part.stat().st_size if part.is_file() else None
                if offset != size:
                    try:
                        _stream(f"{base}/repo?{query}", part, size, offset if offset and offset < size else 0,
                                filename, progress, cancel)
                    except UserError as error:
                        if error.code == "hub_hash_mismatch":
                            part.unlink(missing_ok=True)
                        raise
                progress(0.99, "校验下载文件")
                if file_sha256(part, cancel) != expected:
                    part.unlink()
                    raise UserError("ModelScope 下载文件的 SHA-256 校验不匹配", "hub_hash_mismatch", 409)
                check_cancel(cancel)
                target.parent.mkdir(parents=True, exist_ok=True)
                part.replace(target)
    except OSError:
        raise UserError("无法读写模型缓存，请检查磁盘空间和目录权限", "hub_cache_unavailable", 500) from None
    check_cancel(cancel)
    progress(1.0, "下载完成")
    return result
