"""Applicability Job comparing local artifacts on a common, reproducible probe."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .. import model_library
from ..core import UserError, now, uid
from ..db import Workspace
from . import dataset, runtime
from .embeddings import (
    Device,
    DinoBase,
    FeatureSpec,
    cls_matrix,
    document_ref,
    embed_items,
    image_subset,
    open_ref,
    resolve_base,
    validate_repo,
)
from .tasks import TaskType

Verdict = Literal["use_directly", "fine_tune", "train_new", "needs_annotation"]
MetricName = Literal["top1", "miou", "map50", "mask_map50"]
PRIMARY_METRIC: dict[str, MetricName] = {
    "image_classification": "top1", "semantic_segmentation": "miou",
    "object_detection": "map50", "instance_segmentation": "mask_map50",
}


class ApplicabilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=128)
    dataset_id: str | None = Field(default=None, min_length=1, max_length=128)
    snapshot_id: str | None = Field(default=None, min_length=1, max_length=128)
    directory: str | None = Field(default=None, min_length=1, max_length=1000)
    directory_format: Literal["yolo", "coco", "mask_folder", "image_folder"] | None = None
    library_model_ids: list[str] | None = Field(default=None, max_length=30)
    backbone: FeatureSpec = Field(default_factory=FeatureSpec)
    max_images: int = Field(default=128, ge=1, le=256)
    minimum_labelled: int = Field(default=20, ge=8, le=256)
    target_score: float = Field(default=0.8, gt=0, le=1)
    device: Device = "auto"

    @model_validator(mode="after")
    def one_source(self) -> ApplicabilityRequest:
        if sum(item is not None for item in (self.dataset_id, self.snapshot_id, self.directory)) != 1:
            raise ValueError("请选择一个探针来源")
        if self.directory and not Path(self.directory).is_absolute():
            raise ValueError("探针目录必须使用绝对路径")
        if self.directory_format and not self.directory:
            raise ValueError("标注格式仅用于探针目录")
        return self


class Distance(BaseModel):
    reference_images: int
    probe_images: int
    centroid_cosine: float | None = None
    mmd2: float | None = None
    mmd2_p95: float | None = None
    kernel_sigma2: float | None = None
    comparison_images: int = 0
    shifted: bool | None = None


class ModelEvidence(BaseModel):
    id: str
    name: str
    source: Literal["library", "candidate", "huggingface"]
    sha256: str | None = None
    distance: Distance | None = None
    reference_split_id: str | None = None
    reference_snapshot_id: str | None = None
    reference_snapshot_sha256: str | None = None
    overlap_images: int = 0
    scored_images: int = 0
    classes_present: list[str] = Field(default_factory=list)
    metrics: dict | None = Field(default=None, exclude_if=lambda value: value is None)
    limitations: list[str] = Field(default_factory=list)


class ProbeExample(BaseModel):
    image_id: str
    name: str
    sha256: str


class ApplicabilityReport(BaseModel):
    id: str
    job_id: str
    verdict: Verdict
    reason: str
    recommended_id: str | None = None
    primary_metric: MetricName
    target_score: float
    minimum_labelled: int
    source_type: Literal["snapshot", "dataset", "directory"]
    source_id: str | None = None
    source_sha256: str
    locked_images_excluded: int
    image_count: int
    labelled_images: int
    models: list[ModelEvidence]
    omitted_library_models: int = 0
    examples: list[ProbeExample]
    base: DinoBase
    created_at: str


def _lineage(ws: Workspace, data: dict) -> dict | None:
    """Verify that an artifact's declared training source is still available and unchanged."""
    try:
        snapshot = ws.get("cv_snapshot", data["snapshot_id"])
        split = ws.get("cv_split", data["split_id"])
    except (KeyError, UserError):
        return None
    if split["data"]["snapshot_id"] != snapshot["id"]:
        return None
    if data.get("snapshot_sha256", snapshot["data"]["sha256"]) != snapshot["data"]["sha256"]:
        return None
    if data.get("split_sha256", split["data"]["sha256"]) != split["data"]["sha256"]:
        return None
    return {"snapshot": document_ref(snapshot), "split": document_ref(split)}


def _models(ws: Workspace, root: Path, task: dict, selected: list[str] | None) -> tuple[list[dict], int]:
    task_type = task["data"]["task_type"]
    references = task["data"].get("references", [])
    candidates = ws.list("cv_candidate", task["id"])
    library = {item.id: item for item in model_library.scan(task=None)}
    recorded = [item["id"] for item in references if item["source"] == "library"]
    discovered = ([model.id for model in library.values() if model_library.task_compatible(model.task, task_type)]
                  if selected is None else selected)
    identifiers = list(dict.fromkeys([*recorded, *discovered]))
    models = []
    included_candidates = set()
    for name in identifiers[:60]:
        model = library.get(name)
        if model is None:
            models.append({"source": "library", "id": name, "name": name})
            continue
        source = model.model_dump()
        models.append(source | {"source": "library", "reference": _lineage(ws, model.lineage or {})})
        if model.available:
            included_candidates.add((model.lineage or {}).get("candidate_id"))
    for candidate in candidates:
        data = candidate["data"]
        if candidate["id"] not in included_candidates:
            models.append({
                "id": candidate["id"], "name": candidate["name"], "task": data["task_type"],
                "source": "candidate", "family": data.get("family"), "architecture": data.get("family", "yolo"),
                "path": str(root / data["onnx_rel"]), "sha256": data["onnx_sha256"], "classes": data["classes"],
                "reference": _lineage(ws, data), "input_size": data["input_size"],
                "preprocessing": data.get("preprocessing") or (
                    {"type": "resize_shorter_center_crop", "size": data["input_size"][0],
                     "output": "probabilities"} if data["task_type"] == "image_classification" else {}),
            })
    models.extend({"source": "huggingface", "id": item["id"], "name": item["id"]}
                  for item in references if item["source"] == "huggingface")
    return models, max(len(identifiers) - 60, 0)


def submit_check(ws: Workspace, jobs, body: ApplicabilityRequest, *, operation_key: str | None = None,
                 owner_run_id: str | None = None) -> dict:
    from .service import _devices, _revision, active_task, root

    base = root(ws)
    validate_repo(body.backbone.repo_id)
    device, runner_device = _devices(body.device)
    with ws.lock:
        task = active_task(ws, body.task_id)
        if body.snapshot_id:
            snapshot = ws.get("cv_snapshot", body.snapshot_id)
            source = {"type": "snapshot", **document_ref(snapshot)}
        elif body.dataset_id:
            item = ws.get("cv_dataset", body.dataset_id)
            data = item["data"]
            revision = _revision(ws, item, None)
            source = {"type": "dataset", "id": item["id"], "rel": data["manifest_rel"],
                      "sha256": data["manifest_sha256"],
                      "revision": {"rel": revision["path_rel"], "sha256": revision["sha256"]}}
        else:
            source = {"type": "directory", "directory": body.directory, "format": body.directory_format}
        # The worker reads only immutable manifests, so state changes after submission do not change this probe.
        snapshots = {item["id"]: document_ref(item) for item in ws.list("cv_snapshot")}
        locks = [{"snapshot": snapshots[item["data"]["snapshot_id"]], "split": document_ref(item)}
                 for item in ws.list("cv_split") if item["data"].get("test_locked")
                 and item["data"]["snapshot_id"] in snapshots]
        models, omitted = _models(ws, base, task, body.library_model_ids)
        return jobs.submit(
            "cv", f"适用性检查 · {task['name']}",
            {"op": "applicability", "task_id": task["id"], "task_type": task["data"]["task_type"],
             "classes": task["data"].get("classes", []), "source": source, "models": models,
             "omitted_library_models": omitted, "locked_splits": locks, "request": body.model_dump(),
             "device": device, "runner_device": runner_device},
            operation_key=operation_key, owner_run_id=owner_run_id,
        )


def sample_images(images: list[dict], limit: int) -> list[dict]:
    # Deduplicate bytes and sample in a reproducible order independent of directories or classes.
    unique = {image["sha256"]: image for image in reversed(images)}
    return sorted(unique.values(), key=lambda item: hashlib.sha256(
        f"yzpt-dinov3-probe-v1:{item['sha256']}".encode()).hexdigest())[:limit]


def _read_probe(root: Path, source: dict, limit: int, locked: set[str], cancel, *,
                task_type: TaskType, classes: list[str]) -> tuple[dict, int]:
    if source["type"] == "snapshot":
        document = open_ref(root, source)
    elif source["type"] == "dataset":
        document = dataset.snapshot_document(open_ref(root, source), open_ref(root, source["revision"]), {})
    elif source.get("format"):
        manifest, revision = dataset.import_dataset(
            root, Path(source["directory"]), task_type=task_type, data_format=source["format"],
            classes=classes or None, cancel=cancel,
        )
        document = dataset.snapshot_document(manifest, revision, {})
    else:
        folder = dataset._source_root(Path(source["directory"]))
        images = []
        for index, path in enumerate(dataset._images(folder)):
            if cancel is not None and cancel.is_set():
                raise UserError("已取消", "cancelled")
            images.append({"id": f"p{index:06d}", "sha256": dataset.file_digest(path),
                           "file": path.relative_to(folder).as_posix(), "path": path})
        selected = sample_images([image for image in images if image["sha256"] not in locked], limit)
        for image in selected:
            blob, digest = dataset.store_blob(root, image.pop("path"))
            if digest != image["sha256"]:
                raise UserError("探针图像在读取时发生变化", "cv_source_changed")
            image["blob"] = blob
        return {"images": selected, "classes": [], "task_type": None}, sum(
            image["sha256"] in locked for image in images)
    eligible = [image for image in document["images"] if image["sha256"] not in locked]
    return document | {"images": sample_images(eligible, limit)}, len(document["images"]) - len(eligible)


def domain_distance(reference: np.ndarray, probe: np.ndarray) -> Distance:
    """Biased RBF MMD² calibrated by deterministic, disjoint within-reference comparisons."""
    ref_center, probe_center = reference.mean(axis=0), probe.mean(axis=0)
    norm = float(np.linalg.norm(ref_center) * np.linalg.norm(probe_center))
    centroid = 1 - float(np.clip(ref_center @ probe_center / norm, -1, 1)) if norm > 1e-12 else None
    result = Distance(reference_images=len(reference), probe_images=len(probe), centroid_cosine=centroid)
    count = min(len(probe), len(reference) // 2, 64)
    if count < 4:
        return result
    matrix = np.concatenate((reference, probe[:count]))
    squared = np.clip(2 - 2 * matrix @ matrix.T, 0, 4)
    internal = squared[:len(reference), :len(reference)]
    pairs = internal[np.triu_indices(len(reference), 1)]
    sigma2 = max(float(np.median(pairs)), 1e-6)
    kernel = np.exp(-squared / (2 * sigma2))

    def statistic(left: np.ndarray, right: np.ndarray) -> float:
        return max(0., float(kernel[np.ix_(left, left)].mean() + kernel[np.ix_(right, right)].mean()
                             - 2 * kernel[np.ix_(left, right)].mean()))

    rng = np.random.default_rng(0)
    null = []
    for _ in range(128):
        order = rng.permutation(len(reference))[:2 * count]
        null.append(statistic(order[:count], order[count:]))
    observed = statistic(np.arange(count), np.arange(len(reference), len(reference) + count))
    threshold = float(np.quantile(null, 0.95))
    return result.model_copy(update={"mmd2": observed, "mmd2_p95": threshold, "kernel_sigma2": sigma2,
                                     "comparison_images": count, "shifted": observed > threshold + 1e-8})


def verdict_for(models: list[ModelEvidence], metric: str, target: float,
                minimum: int, classes: list[str], labelled: int) -> tuple[Verdict, str, str | None]:
    if labelled < minimum:
        return "needs_annotation", "insufficient_labels", None
    sufficient = [(item, item.metrics[metric]) for item in models if item.metrics
                  and item.metrics.get(metric) is not None and item.scored_images >= minimum
                  and set(classes) <= set(item.classes_present)]
    if not sufficient:
        if any(item.metrics is not None for item in models):
            return "needs_annotation", "insufficient_independent_labels", None
        return "train_new", "no_comparable_model", None
    sufficient.sort(key=lambda value: value[1], reverse=True)
    for model, score in sufficient:
        if score >= target and model.distance is not None and model.distance.shifted is False:
            return "use_directly", "target_met_no_shift", model.id
    model, score = sufficient[0]
    if score >= target / 2:
        return "fine_tune", "transfer_candidate", model.id
    return "train_new", "probe_scores_low", None


def _score_model(root: Path, model: dict, images: list[dict], document: dict, task_type: str,
                 directory: Path, cancel) -> dict:
    from .onnx_probe import ProbeModel

    classes, model_classes = document["classes"], model["classes"]
    if len(model_classes) != len(classes) or set(model_classes) != set(classes):
        return {"limitations": ["class_mismatch"]}
    path = Path(model["path"])
    if dataset.file_digest(path) != model["sha256"]:
        return {"limitations": ["model_hash_mismatch"]}
    if task_type in {"image_classification", "semantic_segmentation"}:
        preprocessing = {"size": model["input_size"][0], **model.get("preprocessing", {})}
        return ProbeModel(path, task_type, model_classes, preprocessing, model.get("family")).score(
            root, images, classes, cancel)
    if model.get("family") != "yolo" and "yolo" not in model.get("architecture", "").lower():
        return {"limitations": ["unsupported_decoder"]}
    mapping = [model_classes.index(value) for value in classes]
    label_images = [image | {"objects": [obj | {"class_id": mapping[obj["class_id"]]}
                                         for obj in image["objects"]]} for image in images]
    present = sorted({obj["class_id"] for image in images for obj in image["objects"]})
    if not present:
        return {"limitations": ["insufficient_independent_labels"]}
    export = dataset.export_yolo(
        root, document | {"images": label_images, "classes": model_classes},
        {"assignment": {image["id"]: "val" for image in label_images}}, directory / "data", ("val",),
    )
    scored = runtime.run_operation("yolo_probe_eval", {
        "onnx": str(path), "task": dataset.YOLO_TASK[task_type], "data": str(export),
        "imgsz": model["input_size"][0], "project": str(directory / "val"),
    }, directory / "logs", cancel=cancel, on_message=lambda _: None)
    return {"metrics": scored["metrics"], "classes_present": [classes[index] for index in present]}


def _examples(root: Path, images: list[dict], stage: Path, target: str) -> tuple[list[ProbeExample], dict]:
    samples, staged = [], {}
    for item in images[:6]:
        with Image.open(root / item["blob"]) as source:
            thumb = ImageOps.exif_transpose(source).convert("RGB")
            thumb.thumbnail((320, 320))
            relative = f"examples/{item['id']}.jpg"
            path = stage / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            thumb.save(path, quality=82)
        samples.append(ProbeExample(image_id=item["id"], name=Path(item["file"]).name, sha256=item["sha256"]))
        staged[path.relative_to(root).as_posix()] = f"{target}/{relative}"
    return samples, staged


def run_check(root: Path, params: dict, progress, cancel) -> dict:
    from loguru import logger

    identifier = params["_job_id"]
    body = ApplicabilityRequest.model_validate(params["request"])
    source, task_type = params["source"], params["task_type"]
    locked = set()
    for refs in params["locked_splits"]:
        locked.update(image["sha256"] for image in image_subset(
            open_ref(root, refs["snapshot"]), open_ref(root, refs["split"]), ("test",)))
    document, excluded = _read_probe(root, source, body.max_images, locked, cancel,
                                     task_type=task_type, classes=params["classes"])
    images = document["images"]
    if not images:
        raise UserError("排除锁定测试集后没有可用探针图像", "cv_empty_probe")
    classes = params["classes"] or document["classes"]
    has_labels = document["task_type"] == task_type and set(classes) <= set(document["classes"])
    progress(0.03, "检查 DINOv3 底座授权")
    resolved = resolve_base(body.backbone, cancel=cancel)
    logs = root / "results" / "cv-applicability-logs" / identifier
    base, probe_entries, _ = embed_items(
        root, images, body.backbone, logs / "probe", resolved=resolved, device=params["runner_device"],
        patches=False, progress=lambda value, label: progress(0.05 + 0.2 * value, label), cancel=cancel,
    )
    results = []
    for index, model in enumerate(params["models"]):
        if cancel is not None and cancel.is_set():
            raise UserError("已取消", "cancelled")
        evidence = ModelEvidence(id=model["id"], name=model["name"], source=model["source"], sha256=model.get("sha256"))
        results.append(evidence)
        if model["source"] == "huggingface":
            evidence.limitations.append("hub_reference_only")
            continue
        if not model.get("path") or not Path(model["path"]).is_file():
            evidence.limitations.append("artifact_unavailable")
            continue
        if not model_library.task_compatible(model["task"], task_type):
            evidence.limitations.append("task_mismatch")
            continue
        model_dir = logs / f"model-{index}"
        reference = model.get("reference")
        eligible = images
        if reference:
            try:
                snapshot = open_ref(root, reference["snapshot"])
                split = open_ref(root, reference["split"])
            except (UserError, OSError):
                reference = None
        if reference:
            training = image_subset(snapshot, split, ("train",))
            hashes = {image["sha256"] for image in training}
            eligible = [image for image in images if image["sha256"] not in hashes]
            evidence.overlap_images = len(images) - len(eligible)
            evidence.reference_split_id = reference["split"]["id"]
            evidence.reference_snapshot_id = reference["snapshot"]["id"]
            evidence.reference_snapshot_sha256 = reference["snapshot"]["sha256"]
            training = sample_images(training, 256)
            if eligible and training:
                _, reference_entries, _ = embed_items(
                    root, training, body.backbone, model_dir / "reference", resolved=resolved,
                    device=params["runner_device"], patches=False, progress=lambda *_: None, cancel=cancel,
                )
                evidence.distance = domain_distance(
                    cls_matrix([reference_entries[i["id"]] for i in training]),
                    cls_matrix([probe_entries[i["id"]] for i in eligible]),
                )
                if evidence.distance.shifted is None:
                    evidence.limitations.append("reference_sample_small")
            else:
                evidence.limitations.append("no_independent_probe")
        else:
            evidence.limitations.append("training_reference_missing")
        if has_labels and eligible:
            try:
                evaluated = _score_model(root, model, eligible, document, task_type, model_dir / "score", cancel)
                evidence.metrics = evaluated.get("metrics")
                evidence.classes_present = evaluated.get("classes_present", [])
                evidence.limitations.extend(evaluated.get("limitations", []))
                if evidence.metrics is not None:
                    evidence.scored_images = len(eligible)
            except Exception as error:
                if isinstance(error, UserError) and error.code == "cancelled":
                    raise
                logger.warning("Applicability inference failed for {}: {}", model["id"], type(error).__name__)
                evidence.limitations.append("inference_failed")
        progress(0.25 + 0.65 * (index + 1) / len(params["models"]), "比较模型证据")
    primary = PRIMARY_METRIC[task_type]
    labelled = len(images) if has_labels else 0
    verdict, reason, recommended = verdict_for(results, primary, body.target_score, body.minimum_labelled,
                                              classes, labelled)
    check_id = uid()
    target, stage = f"results/cv-applicability/{check_id}", root / "cache" / identifier / "applicability"
    examples, staged = _examples(root, images, stage, target)
    source_sha256 = hashlib.sha256(dataset.canonical({
        "source": {key: value for key, value in source.items() if key != "directory"},
        "images": [image["sha256"] for image in images],
    })).hexdigest()
    report = ApplicabilityReport(
        id=check_id, job_id=identifier, verdict=verdict, reason=reason, recommended_id=recommended, primary_metric=primary,
        target_score=body.target_score, minimum_labelled=body.minimum_labelled,
        source_type=source["type"], source_id=source.get("id"), source_sha256=source_sha256,
        locked_images_excluded=excluded, image_count=len(images), labelled_images=labelled, models=results,
        omitted_library_models=params["omitted_library_models"], examples=examples, base=base, created_at=now(),
    ).model_dump(exclude_none=True)
    report_path = stage / "report.json"
    dataset.write_document(report_path, report)
    report_rel = f"{target}/report.json"
    staged[report_path.relative_to(root).as_posix()] = report_rel
    return {"op": "applicability", "applicability": report, "staged": staged, "files": [report_rel]}
