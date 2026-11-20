"""Metadata, discovery, and transfer for project files."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import stat
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..core import UserError
from .context import AgentDependencies

PathResolver = Callable[[Path, str], Path]
PageOffset = Annotated[int, Field(ge=0)]
PageSize = Annotated[int, Field(ge=1, le=100)]
COPY_TEMP_PREFIX = ".yzpt-copy-"


class FileStat(BaseModel):
    path: str
    kind: Literal["file", "directory"]
    size_bytes: int | None
    modified_at: str


class FileGlob(BaseModel):
    paths: list[str]
    next_offset: int | None = None


class FileChecksum(BaseModel):
    path: str
    size_bytes: int
    sha256: str


class FileCopy(FileChecksum):
    source: str


class DirectoryCreated(BaseModel):
    path: str
    created: bool


class LineMatch(BaseModel):
    line: int
    text: str


class FileTextSearch(BaseModel):
    path: str
    matches: list[LineMatch]
    next_offset: int | None = None


def _signature(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _regular_file(path: Path) -> os.stat_result:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ModelRetry("请选择项目中的常规文件")
    return info


def _visible_entry(path: Path, root: Path, resolve_path: PathResolver) -> bool:
    try:
        info = path.lstat()
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return False
        resolve_path(root, path.relative_to(root).as_posix())
    except (OSError, UserError, ModelRetry):
        return False
    return True


def _matching_paths(
    root: Path, parent: Path, pattern: str, recursive: bool, resolve_path: PathResolver,
) -> Iterator[str]:
    for directory, subdirs, files in os.walk(parent):
        base = Path(directory)
        subdirs[:] = sorted(
            (name for name in subdirs if _visible_entry(base / name, root, resolve_path))
            if recursive else (),
        )
        for name in sorted(files):
            item = base / name
            if fnmatch.fnmatch(name, pattern) and _visible_entry(item, root, resolve_path):
                yield item.relative_to(root).as_posix()


def register_file_utilities(
    tools: FunctionToolset[AgentDependencies], *, resolve_path: PathResolver,
    mutation_path: PathResolver,
) -> None:
    def resolve(ctx: RunContext[AgentDependencies], reference: str) -> tuple[Path, Path]:
        ctx.deps.check_binding()
        root = ctx.deps.workspace.require().resolve()
        return root, resolve_path(root, reference)

    def writable_root(ctx: RunContext[AgentDependencies]) -> Path:
        ctx.deps.check_binding()
        if ctx.deps.read_only:
            raise ModelRetry("只读模式未开放项目文件修改")
        return ctx.deps.workspace.require().resolve()

    @tools.tool
    def stat_file(ctx: RunContext[AgentDependencies], path: str) -> FileStat:
        """Inspect project file or directory type, size and modification time."""
        root, target = resolve(ctx, path)
        info = target.stat()
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise ModelRetry("请选择项目中的常规文件或目录")
        directory = stat.S_ISDIR(info.st_mode)
        return FileStat(
            path=target.relative_to(root).as_posix(),
            kind="directory" if directory else "file",
            size_bytes=None if directory else info.st_size,
            modified_at=datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(),
        )

    @tools.tool
    def glob_files(
        ctx: RunContext[AgentDependencies],
        path: str = ".",
        pattern: str = "*",
        recursive: bool = True,
        offset: PageOffset = 0,
        limit: PageSize = 50,
    ) -> FileGlob:
        """Find project files by filename glob, e.g. '*.csv'. Pass any directory as path.

        Searches its subtree by default. Pass recursive=false for direct descendants.
        For more results, pass next_offset as offset with the same search arguments.
        """
        root, parent = resolve(ctx, path)
        if not parent.is_dir():
            raise ModelRetry("请使用项目内的目录路径")
        pattern = pattern.replace("\\", "/")
        if pattern.startswith("**/"):
            pattern = pattern.removeprefix("**/")
        if not pattern or "/" in pattern:
            raise ModelRetry("请把目录填入 path，pattern 只填写文件名模式，例如 *.csv")
        matches = _matching_paths(root, parent, pattern, recursive, resolve_path)
        page = list(islice(matches, offset, offset + limit + 1))
        return FileGlob(paths=page[:limit], next_offset=offset + limit if len(page) > limit else None)

    @tools.tool
    def search_file_text(
        ctx: RunContext[AgentDependencies],
        path: str,
        query: Annotated[str, Field(min_length=1)],
        case_sensitive: bool = False,
        offset: PageOffset = 0,
        limit: PageSize = 20,
    ) -> FileTextSearch:
        """Find a literal string in a UTF-8 project text file, with 1-based line numbers.

        Return short excerpts around matches. Use next_offset to continue matching later lines.
        """
        root, target = resolve(ctx, path)
        _regular_file(target)
        if not query or "\n" in query or "\r" in query:
            raise ModelRetry("请输入单行搜索文字")
        needle = re.compile(re.escape(query), 0 if case_sensitive else re.IGNORECASE)
        matches = []
        next_offset = None
        try:
            with target.open(encoding="utf-8-sig") as stream:
                for number, line in enumerate(islice(stream, offset, None), offset + 1):
                    if "\x00" in line:
                        raise UserError("请选择 UTF-8 文本文件", "file_not_utf8_text", 422)
                    match = needle.search(line)
                    if match is None:
                        continue
                    if len(matches) == limit:
                        next_offset = number - 1
                        break
                    text = line.rstrip("\r\n")
                    start = max(0, match.start() - 100)
                    stop = start + 320
                    excerpt = ("…" if start else "") + text[start:stop]
                    matches.append(LineMatch(line=number, text=excerpt + ("…" if len(text) > stop else "")))
        except UnicodeError as error:
            raise UserError("请选择 UTF-8 文本文件", "file_not_utf8_text", 422) from error
        return FileTextSearch(
            path=target.relative_to(root).as_posix(), matches=matches, next_offset=next_offset,
        )

    @tools.tool
    def hash_file(ctx: RunContext[AgentDependencies], path: str) -> FileChecksum:
        """Compute a whole project file's SHA-256 without returning its contents."""
        root, target = resolve(ctx, path)
        initial = _signature(_regular_file(target))
        with target.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            observed = _signature(os.fstat(stream.fileno()))
        if initial != observed or initial != _signature(target.stat()):
            raise ModelRetry("文件在校验期间发生变化，请重新读取")
        return FileChecksum(path=target.relative_to(root).as_posix(), size_bytes=initial[2], sha256=digest)

    @tools.tool
    def make_directory(ctx: RunContext[AgentDependencies], path: str) -> DirectoryCreated:
        """Create one ordinary project directory. Its parent must already exist."""
        with ctx.deps.workspace.lock:
            root = writable_root(ctx)
            target = mutation_path(root, path)
            try:
                target.mkdir()
            except FileExistsError as error:
                if not target.is_dir():
                    raise ModelRetry("同名文件已存在，请使用其他目录名") from error
                return DirectoryCreated(path=target.relative_to(root).as_posix(), created=False)
        return DirectoryCreated(path=target.relative_to(root).as_posix(), created=True)

    @tools.tool
    def copy_file(ctx: RunContext[AgentDependencies], source: str, destination: str) -> FileCopy:
        """Copy one project file to a new ordinary path. The original and existing files are preserved."""
        root = writable_root(ctx)
        origin = resolve_path(root, source)
        target = mutation_path(root, destination)
        name = origin.name.casefold()
        if origin.suffix.casefold() in {".db", ".sqlite", ".sqlite3", ".dpapi"} or name.endswith(
            (".db-wal", ".db-shm", ".db-journal", ".sqlite-wal", ".sqlite-shm"),
        ):
            raise UserError("项目数据库和私有文件须由应用管理", "managed_file", 403)
        if target.exists():
            raise ModelRetry("目标文件已存在，请使用一个新路径")
        initial = _signature(_regular_file(origin))
        digest = hashlib.sha256()
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="wb", prefix=COPY_TEMP_PREFIX, dir=target.parent, delete=False,
            ) as output:
                temporary = Path(output.name)
                with origin.open("rb") as stream:
                    while block := stream.read(1024 * 1024):
                        output.write(block)
                        digest.update(block)
                    observed = _signature(os.fstat(stream.fileno()))
            with ctx.deps.workspace.lock:
                ctx.deps.check_binding()
                if (
                    initial != observed or initial != _signature(origin.stat())
                    or origin != resolve_path(root, source)
                    or target != mutation_path(root, destination)
                ):
                    raise ModelRetry("复制期间文件或路径已改变，请重新核对")
                # Publish only complete bytes and never replace a file created by another caller.
                if os.name == "nt":
                    temporary.rename(target)
                else:
                    os.link(temporary, target)
        except FileExistsError as error:
            raise ModelRetry("目标文件已存在，请使用一个新路径") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return FileCopy(
            source=origin.relative_to(root).as_posix(),
            path=target.relative_to(root).as_posix(),
            size_bytes=initial[2],
            sha256=digest.hexdigest(),
        )
