"""Add-in model library.

An add-in is a folder holding one ONNX file and a ``model.json`` manifest. Folders are
discovered under the bundled ``resources/models`` directory, the user library
``<YZPT_CONFIG>/models`` and any extra directories in ``YZPT_MODELS``. Bundled weights are
stored in the repository through Git LFS.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .core import UserError

MANIFEST = "model.json"


class ModelManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(default="1", max_length=32)
    task: Literal[
        "plot_segmentation", "panicle_detection", "tiller_detection", "disease_detection",
        "insect_detection", "phenology_classification", "growth_stage_classification",
    ] = "plot_segmentation"
    architecture: str = Field(default="yolo-seg", max_length=64)
    file: str = Field(pattern=r"^[^/\\]+\.onnx$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size_bytes: int = Field(default=0, ge=0)
    source: str = Field(min_length=1, max_length=500)
    input_size: list[int] = Field(default_factory=lambda: [960, 960], min_length=2, max_length=2)
    classes: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.45, ge=0.01, le=1)
    iou: float = Field(default=0.25, gt=0, le=1)
    preprocessing: dict = Field(default_factory=dict)
    provenance: dict = Field(default_factory=dict)


class ModelAddin(ModelManifest):
    model_config = ConfigDict(extra="forbid")

    path: str
    scope: Literal["bundled", "user"]
    available: bool


def directories() -> list[tuple[Path, Literal["bundled", "user"]]]:
    package = Path(__file__).resolve().parents[1]
    config = Path(os.getenv("YZPT_CONFIG", Path.home() / ".yzpt"))
    result: list[tuple[Path, Literal["bundled", "user"]]] = [
        # Development checkout: backend/../resources/models; packaged: resources/models.
        (package.parent / "resources" / "models", "bundled"),
        (package.parent / "models", "bundled"),
        (config / "models", "user"),
    ]
    for extra in filter(None, os.getenv("YZPT_MODELS", "").split(os.pathsep)):
        result.append((Path(extra), "user"))
    return result


def scan(task: str | None = "plot_segmentation") -> list[ModelAddin]:
    models: dict[str, ModelAddin] = {}
    for directory, scope in directories():
        if not directory.is_dir():
            continue
        for manifest in sorted(directory.glob(f"*/{MANIFEST}")):
            try:
                data = ModelManifest.model_validate(json.loads(manifest.read_text("utf-8")))
            except (OSError, ValueError, ValidationError) as error:
                logger.warning("Skipping model manifest {}: {}", manifest, error)
                continue
            if task is not None and data.task != task:
                continue
            weights = (manifest.parent / data.file).resolve()
            if not weights.is_relative_to(manifest.parent.resolve()):
                continue
            # A Git LFS pointer (weights not pulled) is not a usable model.
            available = weights.is_file() and (
                not data.size_bytes or weights.stat().st_size == data.size_bytes
            )
            # Earlier directories win, so a bundled model cannot be shadowed by a user copy.
            models.setdefault(
                data.id,
                ModelAddin(
                    **data.model_dump(),
                    path=str(weights),
                    scope=scope,
                    available=available,
                ),
            )
    return list(models.values())


def resolve(model_id: str) -> ModelAddin:
    for model in scan(task=None):
        if model.id == model_id:
            if not model.available:
                raise UserError(f"模型文件缺失：{model.name}", "model_missing", 404)
            return model
    raise UserError("模型不在模型库中", "model_not_found", 404)


def user_directory() -> Path:
    return Path(os.getenv("YZPT_CONFIG", Path.home() / ".yzpt")) / "models"


def _legacy_config(path: Path) -> dict[str, str]:
    """Flat ``key: value`` lines of a legacy red-box ``config.yaml`` next to the weights."""
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text("utf-8", errors="replace").splitlines():
            key, separator, value = line.partition(":")
            if separator and not line.startswith((" ", "-", "#")) and value.strip():
                values[key.strip()] = value.strip().strip("'\"")
    return values


def inspect(path: Path) -> dict:
    """Read an ONNX file and check it follows the YOLO segmentation contract."""
    import ast

    import onnxruntime as ort

    try:
        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    except Exception as error:
        raise UserError("无法读取 ONNX 模型", "invalid_model") from error
    inputs, outputs = session.get_inputs(), session.get_outputs()
    shape = inputs[0].shape if inputs else []
    if len(shape) != 4 or shape[1] != 3:
        raise UserError("模型输入须为 NCHW 三波段影像", "unsupported_model")
    if len(outputs) != 2 or len(outputs[0].shape) != 3 or len(outputs[1].shape) != 4:
        raise UserError("模型须为 YOLO 分割 ONNX（检测头与掩膜头）", "unsupported_model")
    meta = session.get_modelmeta().custom_metadata_map
    if meta.get("task") not in (None, "segment"):
        raise UserError("模型不是分割模型", "unsupported_model")
    try:
        names = ast.literal_eval(meta.get("names", "{}"))
        classes = [str(names[key]) for key in sorted(names)] if isinstance(names, dict) else []
    except (ValueError, SyntaxError):
        classes = []
    size = [int(value) if isinstance(value, int) else 960 for value in shape[2:]]
    description = meta.get("description", "")
    return {"input_size": size, "classes": classes, "description": description}


def install(
    path: Path,
    *,
    source: str | None = None,
    name: str | None = None,
    model_id: str | None = None,
    destination: Path | None = None,
) -> ModelAddin:
    """Copy an ONNX segmentation model into the library and write its manifest."""
    import hashlib
    import re
    import shutil

    if path.suffix.lower() != ".onnx" or not path.is_file():
        raise UserError("请选择 ONNX 模型", "invalid_model")
    details = inspect(path)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    duplicate = next((item for item in scan() if item.sha256 == digest and item.available), None)
    if duplicate and model_id in (None, duplicate.id):
        return duplicate
    legacy = _legacy_config(path.parent / "config.yaml")
    slug = re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-") or "model"
    identifier = model_id or f"{slug[:48]}-{digest[:8]}"
    target = (destination or user_directory()) / identifier
    existing = next((item for item in scan() if item.id == identifier), None)
    if existing and existing.sha256 == digest and existing.available:
        return existing
    if existing and existing.scope == "bundled":
        raise UserError("模型库中已有同名模型", "model_exists", 409)
    target.mkdir(parents=True, exist_ok=True)
    weights = target / (re.sub(r"[^\w.-]+", "_", path.stem) + ".onnx")
    shutil.copyfile(path, weights)

    def number(key: str, default: float) -> float:
        try:
            return min(1.0, max(0.01, float(legacy[key])))
        except (KeyError, ValueError):
            return default

    manifest = ModelManifest(
        id=identifier,
        name=name or legacy.get("display_name") or path.stem,
        architecture=legacy.get("type", "yolo-seg").replace("_", "-"),
        file=weights.name,
        sha256=digest,
        size_bytes=weights.stat().st_size,
        source=source or details["description"] or path.name,
        input_size=details["input_size"],
        classes=details["classes"],
        confidence=number("confidence_threshold", 0.45),
        iou=number("nms_threshold", 0.25),
    )
    (target / MANIFEST).write_text(
        json.dumps(manifest.model_dump(), ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    installed = next((item for item in scan() if item.id == identifier), None)
    return installed or ModelAddin(
        **manifest.model_dump(), path=str(weights), scope="user", available=True
    )


def _user_manifest(model_id: str) -> Path:
    model = next((item for item in scan() if item.id == model_id), None)
    if model is None:
        raise UserError("模型不在模型库中", "model_not_found", 404)
    if model.scope != "user":
        raise UserError("随软件提供的模型不可修改", "model_readonly", 403)
    return Path(model.path).parent / MANIFEST


def remove(model_id: str) -> None:
    import shutil

    shutil.rmtree(_user_manifest(model_id).parent)
