"""Protected provider continuation state, separate from public transcripts and artifacts."""

from __future__ import annotations

import hashlib
import json
from importlib.metadata import version
from pathlib import Path

from pydantic_ai.messages import ModelMessagesTypeAdapter, ThinkingPart

from ..core import UserError, inside, uid
from .credentials import _dpapi


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()


def _model_identity(config: dict) -> dict:
    return {key: config.get(key) for key in ("provider", "model_id", "base_url", "credential_ref")}


def context_path(root: Path, run_id: str) -> Path:
    return inside(root, f"results/agent/{run_id}/provider-context.dpapi")


def save_protocol_context(root: Path, run_id: str, messages, public_messages, config: dict) -> bool:
    path = context_path(root, run_id)
    if not path.exists() and not any(
        isinstance(part, ThinkingPart) for message in messages for part in message.parts
    ):
        return False
    public = json.loads(ModelMessagesTypeAdapter.dump_json(public_messages))
    envelope = {
        "schema_version": 1, "run_id": run_id,
        "sdk_version": version("pydantic-ai-slim"),
        "model_fingerprint": _hash(_model_identity(config)),
        "public_checkpoint_sha256": _hash(public),
        "messages": json.loads(ModelMessagesTypeAdapter.dump_json(messages)),
    }
    # Encrypt before touching disk; neither a temporary nor a final file contains plaintext.
    encrypted = _dpapi(json.dumps(envelope, ensure_ascii=False).encode("utf-8"), True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uid() + ".tmp")
    temporary.write_bytes(encrypted)
    temporary.replace(path)
    return True


def load_protocol_context(root: Path, run_id: str, public: list, config: dict, *, required: bool = False):
    path = context_path(root, run_id)
    if not path.exists():
        if required:
            raise UserError("模型协议快照缺失，公开会话记录已保留", "protocol_context_unavailable", 409)
        return None
    try:
        envelope = json.loads(_dpapi(path.read_bytes(), False))
        if envelope.get("run_id") != run_id or envelope.get("schema_version") != 1:
            raise ValueError("identity")
        if envelope.get("sdk_version") != version("pydantic-ai-slim"):
            raise ValueError("version")
        if envelope.get("public_checkpoint_sha256") != _hash(public):
            raise ValueError("checkpoint")
        if envelope.get("model_fingerprint") != _hash(_model_identity(config)):
            raise UserError("模型配置已改变，请创建新会话", "protocol_context_model_changed", 409)
        return ModelMessagesTypeAdapter.validate_python(envelope["messages"])
    except (OSError, ValueError, TypeError, KeyError, UserError) as error:
        if isinstance(error, UserError) and error.code == "protocol_context_model_changed":
            raise
        raise UserError("模型协议快照不可用，公开会话记录已保留", "protocol_context_unavailable", 409) from error
