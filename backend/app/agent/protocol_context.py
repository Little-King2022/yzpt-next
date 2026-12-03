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
        if path.exists():
            # Keep the last pair recoverable if the process exits before the DB commit.
            write_local_file(path.with_name("provider-context.previous.fernet"), path.read_bytes())
        write_local_file(path, encrypted)
    except (OSError, ValueError):
        raise UserError("无法保存模型续跑状态", "protocol_context_unavailable", 409) from None
    return True


def _public_prefix(older: list, newer: list) -> bool:
    """The SDK can refresh instructions on the last request when advancing a snapshot."""
    if not older or len(newer) <= len(older) or older[:-1] != newer[:len(older) - 1]:
        return False
    a, b = older[-1], newer[len(older) - 1]
    if a.get("kind") != "request" or b.get("kind") != "request":
        return False
    return {k: v for k, v in a.items() if k != "instructions"} == {
        k: v for k, v in b.items() if k != "instructions"}


def load_protocol_context(root: Path, run_id: str, public: list, config: dict, *, settings: Settings,
                          required: bool = False, allow_interrupted_advance: bool = False):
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
        if envelope.get("model_fingerprint") != _hash(_model_identity(config)):
            raise UserError("模型配置已改变，请创建新会话", "protocol_context_model_changed", 409)
        expected = _hash(public)
        if envelope.get("public_checkpoint_sha256") != expected:
            previous = path.with_name("provider-context.previous.fernet")
            if not legacy and previous.is_file():
                backup = json.loads(_cipher(settings).decrypt(previous.read_bytes()))
                if (backup.get("run_id") == run_id and backup.get("schema_version") == 1
                        and backup.get("sdk_version") == envelope["sdk_version"]
                        and backup.get("model_fingerprint") == envelope["model_fingerprint"]
                        and backup.get("public_checkpoint_sha256") == expected):
                    return ModelMessagesTypeAdapter.validate_python(backup["messages"])
            if allow_interrupted_advance:
                from .persistence import public_history

                messages = ModelMessagesTypeAdapter.validate_python(envelope["messages"])
                projected = json.loads(ModelMessagesTypeAdapter.dump_json(public_history(messages)))
                if (_hash(projected) == envelope["public_checkpoint_sha256"]
                        and _public_prefix(public, projected)):
                    # Roll forward only an authenticated, recorded extension of this checkpoint.
                    # Do not invent provider content, replay missing tools or accept changed user data.
                    return messages
            raise ValueError("checkpoint")
        return ModelMessagesTypeAdapter.validate_python(envelope["messages"])
    except (OSError, ValueError, TypeError, KeyError, InvalidToken, UserError) as error:
        if isinstance(error, UserError) and error.code == "protocol_context_model_changed":
            raise
        raise UserError("模型协议快照不可用，公开会话记录已保留", "protocol_context_unavailable", 409) from error
