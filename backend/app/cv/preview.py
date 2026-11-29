"""Bounded, annotated previews of immutable Model Ops datasets."""

from __future__ import annotations

import hashlib
import io
from collections import Counter, deque
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw
from pydantic import BaseModel, Field

from ..core import UserError
from ..db import Workspace
from .dataset import read_document

PREVIEW_SIZE = (720, 480)
FULL_PREVIEW_SIZE = (1600, 1200)
PALETTE = (
    (17, 112, 95), (215, 91, 71), (65, 105, 225), (218, 155, 42),
    (130, 81, 185), (31, 146, 168), (197, 65, 130), (83, 132, 55),
)
MAX_OVERVIEW_SAMPLES = 12
MAX_SAMPLE_CLASSES = 12


class DatasetSample(BaseModel):
    id: str
    file: str
    width: int
    height: int
    group: str = ""
    object_count: int = 0
    class_counts: dict[str, int] = Field(default_factory=dict)
    preview_url: str


class DatasetSamplePage(BaseModel):
    dataset_id: str
    task_type: str
    classes: list[str]
    total: int
    offset: int
    limit: int
    samples: list[DatasetSample]


class DatasetOverviewSample(DatasetSample):
    source_split: str | None
    class_counts_truncated: bool


class DatasetOverview(BaseModel):
    dataset_id: str
    task_type: str
    total: int
    group_count: int
    source_split_counts: dict[str, int]
    samples: list[DatasetOverviewSample]


@lru_cache(maxsize=16)
def _cached_document(path: str, digest: str) -> dict:
    return read_document(Path(path), digest)


def _documents(ws: Workspace, dataset_id: str) -> tuple[dict, dict, dict, str]:
    dataset = ws.get("cv_dataset", dataset_id)
    root = ws.require()
    manifest = _cached_document(
        str(root / dataset["data"]["manifest_rel"]), dataset["data"]["manifest_sha256"],
    )
    annotation = ws.get("annotation_set", dataset["data"]["annotation_set_id"])
    revision_number = annotation["data"]["current_revision"]
    revision = next(
        (item for item in annotation["data"]["revisions"] if item["revision"] == revision_number),
        None,
    )
    if revision is None:
        raise UserError("数据集标注修订不存在", "cv_revision_missing", 404)
    annotations = _cached_document(str(root / revision["path_rel"]), revision["sha256"])
    return dataset, manifest, annotations, revision["sha256"]


def _annotation_items(annotations: dict) -> dict[str, dict]:
    return {str(item["image_id"]): item for item in annotations.get("items", [])}


def _class_counts(item: dict, classes: list[str], task_type: str) -> dict[str, int]:
    if task_type == "image_classification":
        label = item.get("label")
        return {classes[label]: 1} if isinstance(label, int) and 0 <= label < len(classes) else {}
    counts = Counter(
        int(obj["class_id"]) for obj in item.get("objects", [])
        if isinstance(obj.get("class_id"), int) and obj.get("review") != "rejected"
    )
    return {classes[index]: count for index, count in sorted(counts.items()) if 0 <= index < len(classes)}


def _sample(dataset_id: str, image: dict, class_counts: dict[str, int]) -> dict:
    identifier = str(image["id"])
    return {
        "id": identifier, "file": str(image.get("file", identifier)),
        "width": int(image.get("width", 0)), "height": int(image.get("height", 0)),
        "group": str((image.get("groups") or {}).get("group", "")),
        "object_count": sum(class_counts.values()), "class_counts": class_counts,
        "preview_url": f"/api/v1/cv/datasets/{dataset_id}/samples/{identifier}.jpg",
    }


def dataset_samples(ws: Workspace, dataset_id: str, offset: int = 0, limit: int = 12) -> DatasetSamplePage:
    _dataset, manifest, annotations, _revision_sha = _documents(ws, dataset_id)
    images = manifest.get("images", [])
    offset = max(0, min(offset, len(images)))
    limit = max(1, min(limit, 24))
    task_type = str(manifest.get("task_type", ""))
    classes = [str(item) for item in manifest.get("classes", [])]
    by_image = _annotation_items(annotations)
    samples = []
    for image in images[offset:offset + limit]:
        identifier = str(image["id"])
        item = by_image.get(identifier, {})
        class_counts = _class_counts(item, classes, task_type)
        samples.append(DatasetSample.model_validate(_sample(dataset_id, image, class_counts)))
    return DatasetSamplePage(dataset_id=dataset_id, task_type=task_type, classes=classes,
                             total=len(images), offset=offset, limit=limit, samples=samples)


def dataset_overview(ws: Workspace, dataset_id: str, limit: int = MAX_OVERVIEW_SAMPLES) -> DatasetOverview:
    """Interleave source splits, then groups, before taking a second sample from a group."""
    _dataset, manifest, annotations, _revision_sha = _documents(ws, dataset_id)
    images = manifest.get("images", [])
    task_type = str(manifest.get("task_type", ""))
    classes = [str(item) for item in manifest.get("classes", [])]
    limit = max(1, min(limit, MAX_OVERVIEW_SAMPLES))
    group_names: set[str] = set()
    split_counts: Counter[str] = Counter()
    strata: dict[str, dict[str, list[dict]]] = {}
    for image in images:
        groups = image.get("groups") or {}
        split = groups.get("source_split")
        split = split if split in ("train", "val", "test") else "unassigned"
        group = str(groups.get("group", ""))
        if group:
            group_names.add(group)
        split_counts[split] += 1
        samples = strata.setdefault(split, {}).setdefault(group, [])
        if len(samples) < limit:
            samples.append(image)

    by_image = _annotation_items(annotations)
    overview = []
    for rank in range(limit):
        splits = deque((split, deque(samples[rank] for samples in groups.values() if len(samples) > rank))
                       for split, groups in strata.items())
        splits = deque((split, group_samples) for split, group_samples in splits if group_samples)
        if not splits:
            break
        while splits and len(overview) < limit:
            split, group_samples = splits.popleft()
            image = group_samples.popleft()
            if group_samples:
                splits.append((split, group_samples))
            class_counts = _class_counts(by_image.get(str(image["id"]), {}), classes, task_type)
            item = _sample(dataset_id, image, class_counts)
            item["class_counts"] = dict(Counter(class_counts).most_common(MAX_SAMPLE_CLASSES))
            overview.append(DatasetOverviewSample.model_validate(item | {
                "source_split": None if split == "unassigned" else split,
                "class_counts_truncated": len(class_counts) > MAX_SAMPLE_CLASSES,
            }))
        if len(overview) == limit:
            break
    return DatasetOverview(dataset_id=dataset_id, task_type=task_type, total=len(images),
                           group_count=len(group_names), source_split_counts=dict(split_counts), samples=overview)


def _polygon(points: object, sx: float, sy: float) -> list[tuple[float, float]]:
    if not isinstance(points, list):
        return []
    result = []
    for point in points:
        if isinstance(point, list) and len(point) >= 2:
            result.append((float(point[0]) * sx, float(point[1]) * sy))
    return result


def render_sample(ws: Workspace, dataset_id: str, image_id: str, *, overlay: bool = True, full: bool = False) -> tuple[bytes, str]:
    dataset, manifest, annotations, revision_sha = _documents(ws, dataset_id)
    image = next((item for item in manifest.get("images", []) if item.get("id") == image_id), None)
    if image is None:
        raise UserError("数据集样本不存在", "cv_sample_missing", 404)
    root = ws.require()
    path = root / str(image["blob"])
    try:
        with Image.open(path) as source:
            canvas = source.convert("RGB")
    except Exception as error:
        raise UserError("数据集样本无法预览", "cv_sample_unreadable", 422) from error
    original_width, original_height = canvas.size
    target_size = FULL_PREVIEW_SIZE if full else PREVIEW_SIZE
    canvas.thumbnail(target_size, Image.Resampling.LANCZOS)
    if overlay:
        sx = canvas.width / max(1, original_width)
        sy = canvas.height / max(1, original_height)
        task_type = str(manifest.get("task_type", ""))
        item = _annotation_items(annotations).get(image_id, {})
        overlay_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay_layer)
        for obj in item.get("objects", []):
            if obj.get("review") == "rejected":
                continue
            class_id = int(obj.get("class_id", 0))
            color = PALETTE[class_id % len(PALETTE)]
            points = _polygon(obj.get("polygon"), sx, sy)
            if points and task_type in {"instance_segmentation", "semantic_segmentation"}:
                alpha = 112 if task_type == "semantic_segmentation" else 72
                draw.polygon(points, fill=(*color, alpha), outline=(*color, 255), width=2)
                continue
            bbox = obj.get("bbox")
            if isinstance(bbox, list) and len(bbox) >= 4:
                x, y, width, height = (float(value) for value in bbox[:4])
                draw.rectangle((x * sx, y * sy, (x + width) * sx, (y + height) * sy),
                               outline=(*color, 255), width=max(2, round(min(sx, sy) * 2)))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay_layer).convert("RGB")
    stream = io.BytesIO()
    canvas.save(stream, "JPEG", quality=92 if full else 88, optimize=True)
    etag = hashlib.sha256(
        f"{dataset['data']['manifest_sha256']}:{revision_sha}:{image_id}:{int(overlay)}:{int(full)}".encode(),
    ).hexdigest()
    return stream.getvalue(), etag
