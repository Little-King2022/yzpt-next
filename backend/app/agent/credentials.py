"""User-bound Windows DPAPI credentials; plaintext never crosses the desktop API."""

from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path

from ..core import Settings, UserError


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise UserError("受保护凭据需要 Windows", "credential_platform_unsupported")
    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = _Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    local = ctypes.WinDLL("kernel32", use_last_error=True)
    method = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    method.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_Blob)]
    method.restype = ctypes.c_int
    local.LocalFree.argtypes = [ctypes.c_void_p]
    local.LocalFree.restype = ctypes.c_void_p
    if not method(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise UserError("受保护凭据不可用", "credential_unavailable", 409)
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        local.LocalFree(target.data)


def credential_path(settings: Settings, reference: str) -> Path:
    name = hashlib.sha256(reference.encode("utf-8")).hexdigest()
    return settings.directory / "credentials" / (name + ".dpapi")


def read_credential(settings: Settings, reference: str) -> str | None:
    if not reference.startswith("windows:"):
        return os.getenv(reference.removeprefix("env:"))
    path = credential_path(settings, reference)
    if not path.is_file():
        return None
    try:
        return _dpapi(path.read_bytes(), False).decode("utf-8")
    except (OSError, UnicodeError, UserError):
        return None


def write_credential(settings: Settings, reference: str, value: str) -> None:
    if not reference.startswith("windows:") or not value:
        raise UserError("凭据引用或内容无效", "invalid_credential")
    path = credential_path(settings, reference)
    encrypted = _dpapi(value.encode("utf-8"), True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(encrypted)
    temporary.replace(path)


def main():
    import argparse
    import getpass

    from .models import AgentModelConfig

    parser = argparse.ArgumentParser(description="配置本机受保护模型凭据")
    parser.add_argument("reference", help="windows:模型凭据名称")
    parser.add_argument("--config-directory", type=Path, help="桌面应用的配置目录")
    arguments = parser.parse_args()
    reference = AgentModelConfig(credential_ref=arguments.reference).credential_ref
    if not reference.startswith("windows:"):
        parser.error("使用 windows: 名称配置受保护凭据")
    value = getpass.getpass("模型凭据：")
    write_credential(Settings(arguments.config_directory), reference, value)
    print("模型凭据已保存")


if __name__ == "__main__":
    main()
