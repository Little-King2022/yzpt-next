"""Destructive operations on literal workspace file references."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path, PureWindowsPath
from typing import Literal

from ..agent.private_paths import is_private_agent_path
from ..core import UserError, inside

RemovalMode = Literal["trash", "permanent"]
MANAGED_ROOTS = {
    "attachments", "cache", "credentials", "plots", "rasters", "reports", "tables", "thumbnails", "vectors",
}
MANAGED_RESULTS = {"analyses", "phenotyping", "preprocessing", "pointcloud", "raster-regression"}

def _managed(parts: tuple[str, ...]) -> bool:
    names = tuple(part.casefold() for part in parts)
    return (
        any(name.startswith(".") or name in {"node_modules", "__pycache__"} for name in names)
        or names[0] in MANAGED_ROOTS or names[-1].startswith(("yzpt.db", "yzpt.backup-"))
        or (names[0] == "results" and len(names) > 1 and names[1] in MANAGED_RESULTS)
        or (names[:2] == ("results", "agent") and (len(names) < 5 or names[3] != "files"))
    )


def mutation_path(root: Path, reference: str) -> Path:
    """Constrain ordinary file changes away from live references and managed project storage."""
    root = root.resolve()
    resolved = inside(root, reference)
    direct = Path(reference)
    if os.name != "nt" and not direct.is_absolute() and not os.path.lexists(root / direct):
        direct = Path(reference.replace("\\", "/"))
    try:
        relative = direct.relative_to(root) if direct.is_absolute() else direct
    except ValueError as error:
        raise UserError("请使用当前工作区内的实际文件路径", "unsafe_path", 403) from error
    names = tuple(part.casefold() for part in relative.parts)
    if not names or ".." in names or resolved == root:
        raise UserError("请指定工作区中的单个文件或目录名称", "unsafe_path", 403)
    if _managed(relative.parts) or _managed(resolved.relative_to(root).parts) or is_private_agent_path(resolved):
        raise UserError("该路径由应用管理，请使用对应的领域工具", "managed_file", 403)
    direct = root / relative
    for index in range(len(relative.parts)):
        item = root.joinpath(*relative.parts[:index + 1])
        if sys.platform == "win32" and (
            PureWindowsPath(item.name).is_reserved() or ":" in item.name or item.name.endswith((".", " "))
        ):
            raise UserError("该名称是系统保留名称", "invalid_path", 403)
        try:
            info = item.lstat()
        except FileNotFoundError:
            break
        if (stat.S_ISLNK(info.st_mode) or
                (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            raise UserError("文件操作不能通过符号链接或目录联接", "linked_file", 403)
    if direct != resolved and not (direct.exists() and direct.samefile(resolved)):
        raise UserError("文件链接或路径别名不可用于此操作", "linked_file", 403)
    return resolved


def file_identity(path: Path) -> tuple[int, int, int, int]:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
        raise UserError("此操作仅支持普通文件", "not_regular_file", 403)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _windows_trash(path: Path) -> None:
    import pythoncom
    from win32com.shell import shell

    pythoncom.CoInitialize()
    operation = item = None
    try:
        operation = pythoncom.CoCreateInstance(
            shell.CLSID_FileOperation, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IFileOperation,
        )
        # Explicit recycle-on-delete (Windows 8+), with no connected elements, no modal errors,
        # and no legacy SHFileOperation fallback that might destroy an unrecyclable item.
        operation.SetOperationFlags(0x00080000 | 0x00100000 | 0x0400 | 0x2000 | 0x0004)
        item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
        operation.DeleteItem(item, None)
        operation.PerformOperations()
        if operation.GetAnyOperationsAborted():
            raise OSError("Windows cancelled the recycle operation")
    finally:
        item = operation = None
        pythoncom.CoUninitialize()


def move_to_system_trash(path: Path) -> None:
    try:
        if sys.platform == "win32":
            _windows_trash(path)
        else:
            from send2trash import send2trash

            send2trash(str(path))
    except Exception as error:
        raise UserError("系统回收站无法接收此文件", "trash_unavailable", 409) from error
    if os.path.lexists(path):
        raise UserError("文件仍在原位置，回收站操作未完成", "trash_not_completed", 409)


def remove_regular_file(path: Path, mode: RemovalMode) -> None:
    file_identity(path)
    if mode == "trash":
        move_to_system_trash(path)
    else:
        try:
            path.unlink()
        except OSError as error:
            raise UserError("无法永久删除此文件", "file_remove_failed", 409) from error
