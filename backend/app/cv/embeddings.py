"""DINOv3 feature identity, cache orchestration and split-safe extraction."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from ..core import Settings, UserError, now, uid
from ..db import Workspace
from . import dataset, hub, runtime
from .dinov3_io import cached_array

DEFAULT_REPO = "facebook/dinov3-vits16-pretrain-lvd1689m"
DINO_FILES = ("model.safetensors", "config.json", "preprocessor_config.json")
DINOV3_REPOS = frozenset({
    DEFAULT_REPO, "facebook/dinov3-vitb16-pretrain-lvd1689m",
    "facebook/dinov3-vitl16-pretrain-lvd1689m", "facebook/dinov3-vitl16-pretrain-sat493m",
})
DINOV3_HYPERPARAMETERS = {"lr0", "weight_decay"}
Device = Literal["auto", "cpu", "cuda:0"]


class FeatureSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo_id: str = Field(default=DEFAULT_REPO, max_length=200)
    revision: str | None = Field(default=None, max_length=64)
    source: hub.HubSource | None = None
    imgsz: int = Field(default=224, ge=64, le=2048, multiple_of=16)
    batch: int = Field(default=4, ge=1, le=64)


class FeatureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    split_id: str = Field(min_length=1, max_length=128)
    backbone: FeatureSpec = Field(default_factory=FeatureSpec)
    patches: bool = True
    device: Device = "auto"


class DinoPreprocessing(BaseModel):
    type: Literal["dinov3_square"]
    size: int
    interpolation: Literal["bilinear", "bicubic"]
    mean: list[float]
    std: list[float]
    rgb_scale: str
    version: int


class DinoBase(BaseModel):
    repo_id: str
    filename: str
    revision: str
    sha256: str
    size_bytes: int
    source: hub.HubSource
    config_sha256: str
    processor_sha256: str
    features: int
    preprocessing: DinoPreprocessing


class FeatureSummary(BaseModel):
    id: str
    job_id: str
    snapshot_id: str
    split_id: str
    snapshot_sha256: str
    split_sha256: str
    base: DinoBase
    patches: bool
    image_count: int
    unique_images: int
    extracted: int
    cache_hits: int
    created_at: str


def validate_repo(repo: str) -> None:
    if repo not in DINOV3_REPOS:
        raise UserError("请选择支持的 DINOv3 底座", "cv_dinov3_backbone")


def resolve_base(spec: FeatureSpec, expected: dict | None = None, *,
                 cancel: hub.CancelSignal | None = None, settings: Settings | None = None,
                 cached_only: bool = False) -> tuple[dict, Path]:
    validate_repo(spec.repo_id)
    settings = settings or Settings()
    if not cached_only:
        return _load_base(spec, expected, settings, cancel)

    failure = None
    for source, revision in hub.cached_model_revisions(settings, spec.repo_id, DINO_FILES, spec.revision, spec.source):
        pinned = spec.model_copy(update={"source": source, "revision": revision})
        try:
            return _load_base(pinned, expected, settings, cancel, cached_only=True)
        except UserError as error:
            if error.code not in {"hub_download_required", "hub_gated", "hub_unavailable", "hub_not_found"}:
                raise
            if failure is None or failure.code == "hub_download_required":
                failure = error
    raise failure or hub.download_required()


def _load_base(spec: FeatureSpec, expected: dict | None, settings: Settings,
               cancel: hub.CancelSignal | None, *, cached_only: bool = False) -> tuple[dict, Path]:
    cache_only = {"cached_only": True} if cached_only else {}
    weights = hub.download(settings, spec.repo_id, DINO_FILES[0], spec.revision,
                           source=spec.source, cancel=cancel, **cache_only)
    config, processor = (
        hub.download(settings, spec.repo_id, filename, weights.revision, source=weights.source,
                     cancel=cancel, **cache_only)
        for filename in DINO_FILES[1:]
    )
    folder = Path(weights.path).parent
    if any((item.revision, item.source, Path(item.path).parent) != (weights.revision, weights.source, folder)
           for item in (processor, config)):
        raise UserError("DINOv3 底座文件版本或目录不一致", "cv_dinov3_base_mismatch", 409)
    architecture = json.loads(Path(config.path).read_text("utf-8"))
    prep = json.loads(Path(processor.path).read_text("utf-8"))
    interpolation = {2: "bilinear", 3: "bicubic"}.get(prep.get("resample", 2))
    mean, std = prep.get("image_mean"), prep.get("image_std")
    if (architecture.get("model_type") != "dinov3_vit" or architecture.get("patch_size") != 16
            or not interpolation or not isinstance(mean, list) or not isinstance(std, list)
            or len(mean) != 3 or len(std) != 3 or min(std) <= 0):
        raise UserError("DINOv3 底座配置不兼容", "cv_dinov3_config")
    base = weights.model_dump(exclude={"path"}) | {
        "config_sha256": config.sha256, "processor_sha256": processor.sha256,
        "features": architecture["hidden_size"],
        "preprocessing": {"type": "dinov3_square", "size": spec.imgsz,
                          "interpolation": interpolation, "mean": mean, "std": std,
                          "rgb_scale": "uint8 / 255", "version": 1},
    }
    if expected is not None and base != expected:
        raise UserError("DINOv3 底座校验值不匹配", "hub_hash_mismatch", 409)
    return base, folder


def spec_for_base(base: dict) -> FeatureSpec:
    return FeatureSpec(repo_id=base["repo_id"], revision=base["revision"], source=base.get("source"),
                       imgsz=base["preprocessing"]["size"])


def feature_key(base: dict, image_sha256: str) -> str:
    identity = {key: base[key] for key in ("repo_id", "revision", "sha256", "preprocessing")}
    return hashlib.sha256(dataset.canonical(identity | {"image_sha256": image_sha256})).hexdigest()


def embed_items(root: Path, images: list[dict], spec: FeatureSpec, directory: Path, *,
                device: str, patches: bool, progress, cancel,
                resolved: tuple[dict, Path] | None = None) -> tuple[dict, dict[str, dict], dict]:
    """Trusted backend API. Input records contain id, sha256 and an immutable workspace blob."""
    if not images:
        raise UserError("没有可提取特征的图像", "cv_empty_features")
    base, base_dir = resolved if resolved is not None else resolve_base(spec, cancel=cancel)
    entries, unique = {}, {}
    for image in images:
        if cancel is not None and cancel.is_set():
            raise UserError("已取消", "cancelled")
        sha = image["sha256"]
        key = feature_key(base, sha)
        cache = root / "features" / "sha256" / key[:2]
        item = {"sha256": sha, "image": str(root / image["blob"]),
                "key": key, "cls_path": str(cache / f"{key}.cls.npy")}
        if patches:
            item["patch_path"] = str(cache / f"{key}.patch.npy")
        entries[image["id"]] = item
        unique[key] = item
    dim = base["features"]
    patch_count = (spec.imgsz // 16) ** 2
    pending = [item for item in unique.values() if not cached_array(item["cls_path"], (dim,))
               or ("patch_path" in item and not cached_array(item["patch_path"], (patch_count, dim)))]
    extracted = 0
    if pending:
        result = runtime.run_operation(
            "dinov3_extract", {"items": pending, "base_dir": str(base_dir), "features": dim,
                               "batch": spec.batch, "preprocessing": base["preprocessing"], "device": device},
            directory, cancel=cancel,
            on_message=lambda msg: progress(msg["value"], msg["message"]) if msg.get("type") == "progress" else None,
        )
        extracted = result["extracted"]
    return base, entries, {"extracted": extracted, "cache_hits": len(unique) - extracted,
                           "unique_images": len(unique)}


def cls_matrix(entries: list[dict]) -> np.ndarray:
    """Read L2-normalized CLS rows in input order. Keep arrays in the backend."""
    rows = np.stack([np.load(item["cls_path"], allow_pickle=False) for item in entries]).astype(np.float64)
    norm = np.linalg.norm(rows, axis=1, keepdims=True)
    if not np.isfinite(rows).all() or np.any(norm <= 0):
        raise UserError("DINOv3 嵌入包含无效数值", "cv_invalid_embeddings")
    return rows / norm


def document_ref(record: dict) -> dict:
    return {"id": record["id"], "rel": record["data"]["path_rel"], "sha256": record["data"]["sha256"]}


def open_ref(root: Path, ref: dict) -> dict:
    return dataset.read_document(root / ref["rel"], ref["sha256"])


def submit_features(ws: Workspace, jobs, body: FeatureRequest, *, operation_key: str | None = None,
                    owner_run_id: str | None = None) -> dict:
    from .service import _devices, active_task, root

    root(ws)
    validate_repo(body.backbone.repo_id)
    split = ws.get("cv_split", body.split_id)
    snapshot = ws.get("cv_snapshot", split["data"]["snapshot_id"])
    task = active_task(ws, snapshot["parent_id"])
    device, runner_device = _devices(body.device)
    return jobs.submit(
        "cv", f"提取 DINOv3 特征 · {task['name']}",
        {"op": "dinov3_features", "task_id": task["id"], "snapshot_ref": document_ref(snapshot),
         "split_ref": document_ref(split), "spec": body.backbone.model_dump(), "patches": body.patches,
         "device": device, "runner_device": runner_device},
        operation_key=operation_key, owner_run_id=owner_run_id,
    )


def image_subset(snapshot: dict, split: dict, subsets: tuple[str, ...]) -> list[dict]:
    return [image for image in snapshot["images"] if split["assignment"].get(image["id"]) in subsets]


def extract_split(root: Path, params: dict, progress, cancel) -> dict:
    snapshot = open_ref(root, params["snapshot_ref"])
    split = open_ref(root, params["split_ref"])
    identifier = params["_job_id"]
    images = image_subset(snapshot, split, ("train", "val"))
    progress(0.02, "检查 DINOv3 底座授权")
    base, entries, counts = embed_items(
        root, images, FeatureSpec.model_validate(params["spec"]), root / "features" / "logs" / identifier,
        device=params["runner_device"], patches=params["patches"],
        progress=lambda value, label: progress(0.05 + 0.9 * value, label), cancel=cancel,
    )
    report = {"id": uid(), "job_id": identifier, "snapshot_id": params["snapshot_ref"]["id"],
              "split_id": params["split_ref"]["id"],
              "snapshot_sha256": params["snapshot_ref"]["sha256"], "split_sha256": params["split_ref"]["sha256"],
              "base": base, "patches": params["patches"], "image_count": len(images), **counts,
              "created_at": now()}
    staged = f"cache/{identifier}/features.json"
    target = f"features/snapshots/{report['snapshot_id']}/{identifier}.json"
    digest = dataset.write_document(root / staged, report | {
        "keys": {name: item["key"] for name, item in entries.items()},
    })
    return {"op": "dinov3_features", "feature_set": report | {"manifest_rel": target, "manifest_sha256": digest},
            "staged": {staged: target}, "files": [target]}
