"""Local API keys, with read access to existing platform-protected keys."""

from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from pathlib import Path

from ..core import Settings, UserError, uid

KEYCHAIN_SERVICE = "YZPT Desktop Model Profiles"


def _keychain():
    from keyring.backends.macOS import Keyring

    return Keyring()


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise UserError("旧版加密数据无法在此设备读取", "credential_platform_unsupported")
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


def key_path(settings: Settings, reference: str) -> Path:
    return credential_path(settings, reference).with_suffix(".key")


def write_local_file(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uid() + ".tmp")
    try:
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(value)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def copy_credential(source: Settings, target: Settings, reference: str) -> None:
    if source.directory != target.directory and (value := read_credential(source, reference)):
        write_credential(target, reference, value)


def read_credential(settings: Settings, reference: str | None) -> str | None:
    if reference is None:
        return None
    try:
        return key_path(settings, reference).read_text("utf-8")
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError):
        return None
    if sys.platform == "darwin":
        from keyring.errors import KeyringError

        try:
            return _keychain().get_password(KEYCHAIN_SERVICE, reference)
        except KeyringError:
            return None
    path = credential_path(settings, reference)
    if not path.is_file():
        return None
    try:
        return _dpapi(path.read_bytes(), False).decode("utf-8")
    except (OSError, UnicodeError, UserError):
        return None


def write_credential(settings: Settings, reference: str, value: str) -> None:
    try:
        write_local_file(key_path(settings, reference), value.encode("utf-8"))
    except OSError:
        raise UserError("无法保存 API 密钥", "credential_unavailable", 409) from None


def delete_credential(settings: Settings, reference: str) -> None:
    try:
        path = key_path(settings, reference)
        if path.exists():
            path.unlink()
            return
    except OSError:
        return
    if sys.platform == "darwin":
        from keyring.errors import KeyringError

        try:
            _keychain().delete_password(KEYCHAIN_SERVICE, reference)
        except KeyringError:
            pass
    elif os.name == "nt":
        try:
            credential_path(settings, reference).unlink(missing_ok=True)
        except OSError:
            pass
