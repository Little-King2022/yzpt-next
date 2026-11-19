"""Protected provider continuation state, separate from public transcripts and artifacts."""

from __future__ import annotations

import hashlib
import json
from importlib.metadata import version
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from pydantic_ai.messages import ModelMessagesTypeAdapter

from ..core import Settings, UserError, inside
from .credentials import _dpapi, write_local_file
from .private_paths import LEGACY_PROVIDER_CONTEXT_NAME, PROVIDER_CONTEXT_NAME


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()


def _model_identity(config: dict) -> dict:
    return {key: config.get(key) for key in ("provider", "model_id", "base_url", "credential_ref")}


def same_model(previous: dict, current: dict) -> bool:
    return (
        _model_identity(previous) == _model_identity(current)
        and (not previous.get("profile_id") or not current.get("profile_id")
             or previous["profile_id"] == current["profile_id"])
    )


def context_path(root: Path, run_id: str, *, legacy: bool = False) -> Path:
    name = LEGACY_PROVIDER_CONTEXT_NAME if legacy else PROVIDER_CONTEXT_NAME
    return inside(root, f"results/agent/{run_id}/{name}")


def _cipher(settings: Settings, *, create: bool = False) -> Fernet:
    path = settings.directory / "provider-context.key"
    with settings.lock:
        if create and not path.exists():
            write_local_file(path, Fernet.generate_key())
        return Fernet(path.read_bytes())


def save_protocol_context(root: Path, run_id: str, messages, public_messages, config: dict, *, settings: Settings) -> bool:
    path = context_path(root, run_id)
    if not path.exists() and messages == public_messages:
        return False
    public = json.loads(ModelMessagesTypeAdapter.dump_json(public_messages))
    envelope = {
        "schema_version": 1, "run_id": run_id,
        "sdk_version": version("pydantic-ai-slim"),
        "model_fingerprint": _hash(_model_identity(config)),
        "public_checkpoint_sha256": _hash(public),
        "messages": json.loads(ModelMessagesTypeAdapter.dump_json(messages)),
    }
    try:
        encrypted = _cipher(settings, create=True).encrypt(json.dumps(envelope, ensure_ascii=False).encode("utf-8"))
        write_local_file(path, encrypted)
    except (OSError, ValueError):
        raise UserError("无法保存模型续跑状态", "protocol_context_unavailable", 409) from None
    return True


def load_protocol_context(root: Path, run_id: str, public: list, config: dict, *, settings: Settings, required: bool = False):
    path = context_path(root, run_id)
    legacy = not path.exists()
    if legacy:
        path = context_path(root, run_id, legacy=True)
    if not path.exists():
        if required:
            raise UserError("模型协议快照缺失，公开会话记录已保留", "protocol_context_unavailable", 409)
        return None
    try:
        encoded = path.read_bytes()
        envelope = json.loads(_dpapi(encoded, False) if legacy else _cipher(settings).decrypt(encoded))
        if envelope.get("run_id") != run_id or envelope.get("schema_version") != 1:
            raise ValueError("identity")
        if envelope.get("sdk_version") != version("pydantic-ai-slim"):
            raise ValueError("version")
        if envelope.get("public_checkpoint_sha256") != _hash(public):
            raise ValueError("checkpoint")
        if envelope.get("model_fingerprint") != _hash(_model_identity(config)):
            raise UserError("模型配置已改变，请创建新会话", "protocol_context_model_changed", 409)
        return ModelMessagesTypeAdapter.validate_python(envelope["messages"])
    except (OSError, ValueError, TypeError, KeyError, InvalidToken, UserError) as error:
        if isinstance(error, UserError) and error.code == "protocol_context_model_changed":
            raise
        raise UserError("模型协议快照不可用，公开会话记录已保留", "protocol_context_unavailable", 409) from error
