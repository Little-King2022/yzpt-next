from __future__ import annotations

import codecs
import hashlib
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select

from ..core import UserError, now, uid
from ..db import Entity, RunEvent, Workspace
from .private_paths import is_private_agent_path, is_private_artifact_record


class ArtifactView(BaseModel):
    id: str
    name: str = ""
    run_id: str | None = None
    job_id: str | None = None
    dataset_id: str | None = None
    observation_id: str | None = None
    path_rel: str | None = None
    sha256: str
    size_bytes: int
    validation_state: str
    storage: str
    created_at: str
    kind: str = ""


class ArtifactPreview(BaseModel):
    artifact_id: str
    text: str
    offset: int
    next_offset: int | None
    size_bytes: int
    encoding: str = "utf-8"
    truncated: bool
    limit: int = Field(ge=1, le=65536)


class ArtifactLocalFile(BaseModel):
    path: str
    name: str


PUBLIC_DELIVERABLE_TYPES: dict[str, str] = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".csv": "text/csv; charset=utf-8",
    ".tsv": "text/tab-separated-values; charset=utf-8",
    ".json": "application/json",
    ".geojson": "application/geo+json",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".zip": "application/zip",
}


def public_artifact_path(workspace, artifact_id: str) -> tuple[Path, str]:
    from ..core import inside

    artifact = artifact_view(workspace, artifact_id)
    if not artifact.path_rel:
        raise UserError("产物文件不可用", "artifact_missing", 404)
    path = inside(workspace.require(), artifact.path_rel)
    if is_private_agent_path(path):
        raise UserError("该文件不支持公开访问", "private_agent_file", 403)
    media_type = PUBLIC_DELIVERABLE_TYPES.get(path.suffix.lower())
    if not media_type:
        raise UserError("暂不支持直接下载或预览该产物格式", "artifact_format_unsupported", 415)
    if not path.is_file():
        raise UserError("产物文件不存在", "artifact_missing", 404)
    return path, media_type


def artifact_image_preview(workspace, artifact_id: str, max_side: int = 1280) -> bytes:
    from ..core import inside
    from .attachments import render_preview

    artifact = artifact_view(workspace, artifact_id)
    if not artifact.path_rel:
        raise UserError("图像产物不可用", "artifact_missing", 404)
    path = inside(workspace.require(), artifact.path_rel)
    if is_private_agent_path(path) or not path.is_file():
        raise UserError("图像产物不存在", "artifact_missing", 404)
    suffix = path.suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
        return render_preview(path, "image", max_side)
    if suffix in {".tif", ".tiff", ".img"}:
        return render_preview(path, "raster", max_side)
    raise UserError("该产物不是可预览的图像格式", "preview_unavailable", 415)


def office_artifact_path(workspace, artifact_id: str) -> Path:
    from ..core import inside
    from .office import OFFICE_TYPES

    artifact = artifact_view(workspace, artifact_id)
    if not artifact.path_rel:
        raise UserError("文档文件不可用", "artifact_missing", 404)
    path = inside(workspace.require(), artifact.path_rel)
    if is_private_agent_path(path):
        raise UserError("该文件不支持公开访问", "private_agent_file", 403)
    if path.suffix.lower() not in OFFICE_TYPES:
        raise UserError("仅支持 DOCX、XLSX 和 PDF", "office_format", 415)
    if not path.is_file():
        raise UserError("文档文件不存在", "artifact_missing", 404)
    return path


def artifact_view(workspace, artifact_id: str) -> ArtifactView:
    record = workspace.get("artifact", artifact_id)
    if is_private_artifact_record(workspace.require(), record):
        raise UserError("该文件不支持公开访问", "private_agent_file", 403)
    data = {"name": record["name"]} | record["data"]
    if data.get("dataset_id"):
        try:
            data["observation_id"] = workspace.get("dataset", data["dataset_id"])["parent_id"]
        except UserError:
            data["observation_id"] = None
    return ArtifactView.model_validate(data)


def artifact_views(workspace: Workspace) -> list[ArtifactView]:
    root = workspace.require()
    records = [
        record for record in workspace.list("artifact")
        if not is_private_artifact_record(root, record)
    ]
    parents: dict[str, str | None] = {}
    if any(record["data"].get("dataset_id") for record in records):
        with workspace.session() as session:
            parents = {
                identifier: parent for identifier, parent in session.execute(
                    select(Entity.id, Entity.parent_id).where(
                        Entity.kind == "dataset", Entity.deleted_at.is_(None),
                    )
                )
            }
    results = []
    for record in records:
        data = {"name": record["name"]} | record["data"]
        if dataset_id := data.get("dataset_id"):
            data["observation_id"] = parents.get(dataset_id)
        results.append(ArtifactView.model_validate(data))
    return results


def artifact_preview(workspace, artifact_id: str, offset: int = 0, limit: int = 16384):
    from ..core import inside

    artifact = artifact_view(workspace, artifact_id)
    if not artifact.path_rel:
        raise UserError("该产物不支持文本预览", "artifact_preview_unavailable")
    path = inside(workspace.require(), artifact.path_rel)
    if is_private_agent_path(path):
        raise UserError("该文件不支持公开访问", "private_agent_file", 403)
    if not path.is_file() or path.suffix.lower() not in {
        ".log",
        ".txt",
        ".json",
        ".jsonl",
        ".csv",
        ".tsv",
        ".py",
        ".ps1",
        ".md",
    }:
        raise UserError("该产物不支持文本预览", "artifact_preview_unavailable")
    offset = max(offset, 0)
    limit = max(1, min(limit, 65536))
    with path.open("rb") as stream:
        stream.seek(offset)
        data = stream.read(limit + 1)
    size = path.stat().st_size
    more = len(data) > limit
    text, consumed = codecs.utf_8_decode(data[:limit], "replace", not more)
    if more and not consumed:
        # A one-byte legacy preview still makes progress on a multibyte character.
        text, consumed = codecs.utf_8_decode(data[:limit], "replace", True)
    return ArtifactPreview(
        artifact_id=artifact_id,
        text=text,
        offset=offset,
        next_offset=offset + consumed if more else None,
        size_bytes=size,
        truncated=offset > 0 or more,
        limit=limit,
    )


ARTIFACT_FIELDS = {
    "id",
    "job_id",
    "run_id",
    "dataset_id",
    "path_rel",
    "sha256",
    "size_bytes",
    "validation_state",
    "storage",
    "created_at",
    "name",
    "kind",
}


def register_file(workspace, run_id: str, path: Path, kind: str) -> dict:
    root = workspace.require().resolve()
    if is_private_agent_path(path):
        raise UserError("该文件不支持公开登记", "private_agent_file", 403)
    path = path.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise UserError("产物文件不存在", "artifact_missing")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    relative = path.relative_to(root).as_posix()
    with workspace.session() as session:
        identifier = uid()
        details = {
            "id": identifier,
            "run_id": run_id,
            "job_id": None,
            "path_rel": relative,
            "sha256": digest.hexdigest(),
            "size_bytes": path.stat().st_size,
            "validation_state": "recorded",
            "storage": "versioned",
            "created_at": now(),
            "name": path.name,
            "kind": kind,
        }
        session.add(
            Entity(
                id=identifier,
                kind="artifact",
                parent_id=run_id,
                name=path.name,
                data=details,
                created_at=now(),
                updated_at=now(),
            )
        )
        session.add(
            RunEvent(
                run_id=run_id,
                data={
                    "schema_version": 1,
                    "at": now(),
                    "workspace_id": workspace.binding()["workspace_id"],
                    "run_id": run_id,
                    "type": "artifact.created",
                    "payload": details,
                },
            )
        )
        return details
