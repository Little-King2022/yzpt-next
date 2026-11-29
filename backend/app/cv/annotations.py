"""Annotation specs, sampling, pixel review and immutable revision history."""

from __future__ import annotations

import io
import random
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Sequence
from copy import deepcopy
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from ..core import UserError, inside, now, uid
from ..db import Entity, Workspace
from . import annotation_checks, service
from . import dataset as data
from .annotation_schemas import (
    AnnotationDiff,
    AnnotationHistory,
    AnnotationImage,
    AnnotationQueue,
    AnnotationRevision,
    AnnotationSample,
    AnnotationSampleList,
    AnnotationSave,
    AnnotationSpec,
    AnnotationSpecView,
    IssueCode,
    SamplingRequest,
    Source,
)
from .preview import _cached_document

GEOMETRIES = {
    "object_detection": {"box"},
    "instance_segmentation": {"polygon", "mask"},
    "semantic_segmentation": {"polygon", "mask"},
    "image_classification": {"class"},
}
ImageSampler = Callable[[Sequence[dict], SamplingRequest], list[dict]]
IMAGE_PREVIEW_SIZE = (1536, 1536)
CHECK_DEFAULTS = {"min_area": 9, "duplicate_iou": 0.9}
BLOCKING_ISSUES = {"out_of_bounds", "invalid_polygon", "invalid_box"}


def _spec_view(record: dict) -> AnnotationSpecView:
    payload = {key: value for key, value in record["data"].items() if key != "name"}
    return AnnotationSpecView(
        **payload, id=record["id"], task_id=record["parent_id"], updated_at=record["updated_at"]
    )


def read_spec(ws: Workspace, task_id: str) -> AnnotationSpecView | None:
    service.root(ws)
    ws.get("cv_task", task_id)
    return next((_spec_view(record) for record in ws.list("annotation_spec", task_id)), None)


def put_spec(ws: Workspace, task_id: str, body: AnnotationSpec) -> AnnotationSpecView:
    service.root(ws)
    with ws.lock:
        task = service.active_task(ws, task_id)
        if body.geometry not in GEOMETRIES.get(task["data"]["task_type"], set()):
            raise UserError("几何类型与建模任务不一致", "cv_geometry_mismatch")
        names = [item.name for item in body.classes]
        task_classes = task["data"].get("classes") or []
        if task_classes and set(names) != set(task_classes):
            raise UserError("标注需求类别与建模任务不一致", "cv_class_mismatch")
        record = read_spec(ws, task_id)
        payload = body.model_dump() | {"name": "标注需求"}
        if record:
            return _spec_view(ws.update("annotation_spec", record.id, payload))
        return _spec_view(ws.add("annotation_spec", payload, task_id))


def review_classes(saved: list[str], spec: AnnotationSpecView | None) -> list[str]:
    if spec is None:
        if not saved:
            raise UserError("请先保存标注需求", "cv_annotation_spec_required", 409)
        return saved
    requested = [item.name for item in spec.classes]
    if saved and set(saved) != set(requested):
        raise UserError(
            f"类别不匹配：数据集 {'、'.join(saved)}，标注需求 {'、'.join(requested)}",
            "cv_class_mismatch", 409,
        )
    return saved or requested


def stratified(images: Sequence[dict], request: SamplingRequest) -> list[dict]:
    """Round-robin across seeded groups. Other samplers receive the same frozen manifest rows."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for image in images:
        key = image["groups"].get(request.group_key)
        if key is None:
            raise UserError(f"图像缺少分组键 {request.group_key}", "cv_group_missing")
        groups[str(key)].append(image)
    rng = random.Random(request.seed)
    keys = sorted(groups)
    rng.shuffle(keys)
    queues = deque()
    for key in keys:
        group = sorted(groups[key], key=lambda image: image["id"])
        rng.shuffle(group)
        queues.append(deque(group))
    selected = []
    while queues and len(selected) < request.limit:
        group = queues.popleft()
        selected.append(group.popleft())
        if group:
            queues.append(group)
    return selected


def sample_row(image: dict, group_key: str = "group") -> AnnotationSample:
    return AnnotationSample(
        id=image["id"],
        file=image["file"],
        width=image["width"],
        height=image["height"],
        group=str(image["groups"].get(group_key, "")),
    )


def sample(
    ws: Workspace,
    dataset_id: str,
    request: SamplingRequest,
    sampler: ImageSampler = stratified,
    *,
    strategy: str = "stratified",
) -> AnnotationSampleList:
    dataset, _ = records(ws, dataset_id)
    images = manifest(ws, dataset)["images"]
    return AnnotationSampleList(
        strategy=strategy,
        group_key=request.group_key,
        samples=[sample_row(image, request.group_key) for image in sampler(images, request)],
    )


def records(ws: Workspace, dataset_id: str) -> tuple[dict, dict]:
    service.root(ws)
    dataset = ws.get("cv_dataset", dataset_id)
    return dataset, ws.get("annotation_set", dataset["data"]["annotation_set_id"])


def manifest(ws: Workspace, dataset: dict) -> dict:
    record = dataset["data"]
    return _cached_document(str(ws.require() / record["manifest_rel"]), record["manifest_sha256"])


def entry(annotation: dict, revision: int | None = None) -> dict:
    info = annotation["data"]
    number = info["current_revision"] if revision is None else revision
    result = next((item for item in info["revisions"] if item["revision"] == number), None)
    if result is None:
        raise UserError("标注修订不存在", "cv_revision_missing", 404)
    return result


def read_revision(ws: Workspace, revision: dict) -> dict:
    return _cached_document(str(ws.require() / revision["path_rel"]), revision["sha256"])


def history(ws: Workspace, dataset_id: str) -> AnnotationHistory:
    _, annotation = records(ws, dataset_id)
    return AnnotationHistory.model_validate(annotation["data"])


def image_row(document: dict, image_id: str) -> dict:
    image = next((image for image in document["images"] if image["id"] == image_id), None)
    if image is None:
        raise UserError("数据集样本不存在", "cv_sample_missing", 404)
    return image


def image_item(document: dict, image_id: str) -> dict:
    return next(
        (item for item in document["items"] if item["image_id"] == image_id),
        {"image_id": image_id, "objects": []},
    )


def objects(item: dict) -> list[dict]:
    if "objects" in item:
        return item["objects"]
    if item.get("label") is None:
        return []
    # Older classification revisions encode a single image-wide label.
    return [{"id": "label", "class_id": item["label"], "source": "import", "review": "accepted"}]


def read_image(
    ws: Workspace, dataset_id: str, image_id: str, revision: int | None = None
) -> AnnotationImage:
    dataset, annotation = records(ws, dataset_id)
    image = image_row(manifest(ws, dataset), image_id)
    saved = read_revision(ws, entry(annotation, revision))
    item = image_item(saved, image_id)
    url = f"/api/v1/cv/datasets/{dataset_id}/annotation/images/{image_id}"
    revision_number = saved["revision"]
    return AnnotationImage(
        image=sample_row(image),
        revision=revision_number,
        classes=saved["classes"],
        objects=[
            obj
            | {
                "has_mask": bool(obj.get("mask")),
                "mask_url": f"{url}/masks/{obj['id']}.png?revision={revision_number}"
                if obj.get("mask")
                else None,
            }
            for obj in objects(item)
        ],
        issues=[issue for issue in saved.get("issues", []) if issue["image_id"] == image_id],
        reviewed_empty=item.get("reviewed_empty", False),
        image_url=f"{url}.jpg",
    )


def render_image(ws: Workspace, dataset_id: str, image_id: str) -> tuple[bytes, str]:
    dataset, _ = records(ws, dataset_id)
    image = image_row(manifest(ws, dataset), image_id)
    path = inside(ws.require(), image["blob"])
    try:
        with Image.open(path) as source:
            source.draft("RGB", IMAGE_PREVIEW_SIZE)
            source.thumbnail(IMAGE_PREVIEW_SIZE, Image.Resampling.LANCZOS, reducing_gap=2.0)
            canvas = source.convert("RGB")
    except Image.DecompressionBombError:
        # GDAL decimates large rasters before constructing a renderer-sized bitmap.
        import rasterio
        from rasterio.enums import Resampling

        with rasterio.open(path) as source:
            scale = min(1536 / source.width, 1536 / source.height, 1.0)
            shape = max(1, round(source.height * scale)), max(1, round(source.width * scale))
            rgb = source.read(
                list(range(1, min(source.count, 3) + 1)),
                out_shape=(min(source.count, 3), *shape),
                out_dtype="uint8",
                resampling=Resampling.bilinear,
            )
            canvas = Image.fromarray(rgb[0] if len(rgb) < 3 else np.moveaxis(rgb, 0, 2)).convert(
                "RGB"
            )
    except (OSError, ValueError) as error:
        raise UserError("数据集样本无法预览", "cv_sample_unreadable", 422) from error
    stream = io.BytesIO()
    canvas.save(stream, "JPEG", quality=90)
    return stream.getvalue(), f'"{image["sha256"]}"'


def render_mask(
    ws: Workspace, dataset_id: str, image_id: str, object_id: str, revision: int
) -> bytes:
    _, annotation = records(ws, dataset_id)
    saved = read_revision(ws, entry(annotation, revision))
    obj = next((row for row in objects(image_item(saved, image_id)) if row["id"] == object_id), {})
    mask = obj.get("mask")
    if mask is None:
        raise UserError("对象没有掩膜", "cv_annotation_mask_missing", 404)
    with Image.open(inside(ws.require(), mask["blob"])) as source:
        source.thumbnail(IMAGE_PREVIEW_SIZE, Image.Resampling.NEAREST)
        canvas = Image.new("RGBA", source.size, (20, 184, 166, 0))
        canvas.putalpha(source.convert("L").point(lambda value: 127 if value else 0))
    stream = io.BytesIO()
    canvas.save(stream, "PNG", optimize=True)
    return stream.getvalue()


def queue(
    ws: Workspace,
    dataset_id: str,
    revision: int | None = None,
    offset: int = 0,
    limit: int = 50,
    *,
    include_pending: bool = False,
    code: IssueCode | None = None,
) -> AnnotationQueue:
    dataset, annotation = records(ws, dataset_id)
    saved = read_revision(ws, entry(annotation, revision))
    files = {row["id"]: row["file"] for row in manifest(ws, dataset)["images"]}
    issues = saved.get("issues", [])
    if include_pending:
        issues = [
            *issues,
            *(
                {
                    "code": "needs_review",
                    "image_id": item["image_id"],
                    "object_ids": [obj["id"]],
                    "class_id": obj["class_id"],
                }
                for item in saved["items"]
                for obj in objects(item)
                if obj["review"] == "unreviewed"
            ),
        ]
    counts = dict(Counter(issue["code"] for issue in issues))
    filtered = [issue for issue in issues if issue["code"] == code] if code is not None else issues
    page = [issue | {"file": files.get(issue["image_id"])} for issue in filtered[offset : offset + limit]]
    return AnnotationQueue(
        revision=saved["revision"], total=len(filtered), counts=counts, issues=page
    )


def diff(
    ws: Workspace, dataset_id: str, revision: int, offset: int = 0, limit: int = 25
) -> AnnotationDiff:
    _, annotation = records(ws, dataset_id)
    record = entry(annotation, revision)
    saved = read_revision(ws, record)
    parent = record.get("parent_revision")
    parent_items = {}
    if parent is not None:
        previous = read_revision(ws, entry(annotation, parent))
        parent_items = {item["image_id"]: item for item in previous["items"]}
    added = changed = rejected = 0
    images = []
    changes = []
    for item in saved["items"]:
        before = parent_items.get(item["image_id"], {})
        if before == item:
            continue
        images.append(item["image_id"])
        old = {obj["id"]: obj for obj in objects(before)}
        for obj in objects(item):
            original = old.get(obj["id"])
            if obj == original:
                continue
            if offset <= added + changed < offset + limit:
                fields = [
                    key
                    for key in ("class_id", "bbox", "polygon", "mask", "source", "review", "score")
                    if original is None or original.get(key) != obj.get(key)
                ]
                changes.append(
                    {
                        "image_id": item["image_id"],
                        "object_id": obj["id"],
                        "fields": fields,
                        "before": _diff_object(original),
                        "after": _diff_object(obj),
                    }
                )
            if original is None:
                added += 1
            else:
                changed += 1
                rejected += obj["review"] == "rejected" and original["review"] != "rejected"
    return AnnotationDiff(
        revision=revision,
        parent_revision=parent,
        added=added,
        changed=changed,
        rejected=rejected,
        issues=len(saved.get("issues", [])),
        images=images[:100],
        total_images=len(images),
        changes=changes,
        total_changes=added + changed,
    )


def _diff_object(obj: dict | None) -> dict | None:
    if obj is None:
        return None
    return {key: value for key, value in obj.items() if key not in {"polygon", "mask"}} | {
        "has_mask": bool(obj.get("mask"))
    }


def require_head(annotation: dict, expected: int) -> dict:
    current = entry(annotation)
    if expected != current["revision"]:
        raise UserError("标注已有新修订，请重新打开后再保存", "cv_annotation_conflict", 409)
    return current


def revision_document(
    previous: dict, parent: dict, source: Source, operation: str, **changes
) -> dict:
    return (
        previous
        | changes
        | {
            "revision": parent["revision"] + 1,
            "parent_revision": parent["revision"],
            "parent_sha256": parent["sha256"],
            "source": source,
            "operation": operation,
        }
    )


def revision_record(document: dict, path_rel: str, digest: str, **metadata) -> dict:
    counts: Counter[str] = Counter()
    pending = 0
    for item in document["items"]:
        for obj in objects(item):
            if obj["review"] != "rejected":
                counts[document["classes"][obj["class_id"]]] += 1
                pending += obj["review"] in {"unreviewed", "flagged"}
    return AnnotationRevision(
        revision=document["revision"],
        parent_revision=document["parent_revision"],
        parent_sha256=document["parent_sha256"],
        sha256=digest,
        source=document["source"],
        operation=document["operation"],
        object_count=sum(counts.values()),
        issue_count=len(document.get("issues", [])),
        created_at=now(),
        **metadata,
    ).model_dump() | {
        "path_rel": path_rel, "classes": document["classes"],
        "class_counts": dict(counts), "pending_count": pending,
    }


def publish_revision(session, row: Entity, record: dict) -> None:
    row.data = row.data | {
        "revisions": [*row.data["revisions"], record],
        "current_revision": record["revision"],
    }
    row.updated_at = now()
    dataset = session.get(Entity, row.parent_id)
    if dataset is not None:
        dataset.data = dataset.data | {
            key: record[key] for key in ("object_count", "class_counts", "pending_count", "issue_count")
        }
        if "classes" in record:
            dataset.data = dataset.data | {"classes": record["classes"]}
        dataset.updated_at = row.updated_at
    Workspace.audit(
        session, "update", row.id, {"kind": "annotation_set", "revision": record["revision"]}
    )


def _edit(image: dict, previous: dict | None, edit, classes: list[str], task_type: str) -> dict:
    if edit.review != "corrected":
        if (
            previous is None
            or edit.class_id is not None
            or edit.bbox is not None
            or edit.polygon is not None
        ):
            raise UserError("接受或拒绝只适用于已有对象", "cv_annotation_edit_invalid")
        return {key: value for key, value in previous.items() if key != "review_before_check"} | {
            "review": edit.review
        }
    obj = dict(previous or {}, id=previous["id"] if previous else uid(), review="corrected")
    obj.pop("review_before_check", None)
    label = edit.class_id if edit.class_id is not None else obj.get("class_id")
    if label is None or label >= len(classes):
        raise UserError("请选择有效类别", "cv_class_mismatch")
    obj["class_id"] = label
    if previous is None:
        obj["source"] = "human"
    if task_type == "image_classification":
        if edit.bbox is not None or edit.polygon is not None:
            raise UserError("分类标签不接受几何", "cv_geometry_mismatch")
        return obj
    if edit.polygon is not None:
        polygon = list(edit.polygon)
        obj["polygon"] = [list(point) for point in polygon]
        xs, ys = zip(*polygon, strict=True)
        obj["bbox"] = [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
    elif edit.bbox is not None:
        obj.update(bbox=list(edit.bbox), polygon=None)
    if edit.bbox is not None or edit.polygon is not None:
        obj.pop("mask", None)
    if task_type.endswith("segmentation") and not obj.get("polygon"):
        raise UserError("分割标签需要多边形或掩膜", "cv_geometry_mismatch")
    if any(
        issue["code"] in BLOCKING_ISSUES
        for issue in annotation_checks.check_image(image, {"objects": [obj]}, CHECK_DEFAULTS)
    ):
        raise UserError("修正后的几何无效或超出图像范围", "cv_annotation_geometry_invalid")
    return obj


def _coverage(obj: dict, width: int, height: int) -> np.ndarray:
    canvas = Image.new("1", (width, height))
    if polygon := obj.get("polygon"):
        ImageDraw.Draw(canvas).polygon([tuple(point) for point in polygon], fill=1)
    return np.asarray(canvas, dtype=bool)


def _mask_pixels(root: Path, obj: dict) -> tuple[tuple[slice, slice], np.ndarray]:
    mask = obj["mask"]
    with Image.open(inside(root, mask["blob"])) as source:
        values = np.asarray(source, dtype=bool)
    x, y = mask["origin"]
    return (slice(y, y + values.shape[0]), slice(x, x + values.shape[1])), values


def _original_pixels(root: Path, obj: dict, original: np.ndarray) -> np.ndarray:
    import cv2

    height, width = original.shape
    pixels = np.zeros_like(original, dtype=bool)
    if obj.get("mask"):
        window, mask = _mask_pixels(root, obj)
        pixels[window] = mask
        return pixels & (original == obj["class_id"] + 1)
    x, y, w, h = obj["bbox"]
    window = (
        slice(max(0, int(y)), min(height, int(np.ceil(y + h)))),
        slice(max(0, int(x)), min(width, int(np.ceil(x + w)))),
    )
    region = (original[window] == obj["class_id"] + 1).astype(np.uint8)
    if not region.any():
        return pixels
    # Paired-mask imports approximate the outline. Recover the original component, including holes.
    _, components = cv2.connectedComponents(region)
    overlaps = components[_coverage(obj, width, height)[window]]
    hits = np.bincount(overlaps)
    if len(hits) > 1:
        pixels[window] = components == (hits[1:].argmax() + 1)
    return pixels


def rebuild_semantic_mask(root: Path, image: dict, previous: dict, item: dict) -> None:
    """Preserve exact imported pixels for unchanged regions and original SAM mask pixels."""
    if not previous.get("mask") and not any(obj.get("mask") for obj in objects(item)):
        return
    existing = {obj["id"]: obj for obj in objects(previous)}
    changes = []
    for obj in objects(item):
        old = existing.get(obj["id"])
        active = obj["review"] != "rejected"
        old_active = old is not None and old["review"] != "rejected"
        if (
            old_active == active
            and old
            and all(old.get(key) == obj.get(key) for key in ("polygon", "mask", "class_id"))
        ):
            continue
        changes.append((obj, old if old_active else None, active))
    if not changes:
        return
    width, height = image["width"], image["height"]
    if width * height > 40_000_000:
        raise UserError("请先切片，再修正这张大图的整幅掩膜", "cv_annotation_mask_too_large", 409)
    original = data.semantic_label_map(root, image | previous)
    labels = original.copy()
    replacements = []
    for obj, old, active in changes:
        pixels = _original_pixels(root, old, original) if old else None
        if pixels is not None:
            labels[pixels] = 0
            if not active and not obj.get("mask") and pixels.any():
                x, y, w, h = map(int, obj["bbox"])
                frozen = pixels[y : y + h, x : x + w]
                obj["mask"] = data.store_label_map(root, frozen) | {
                    "origin": [x, y],
                    "area": int(frozen.sum()),
                }
        if active:
            same_geometry = old and all(old.get(key) == obj.get(key) for key in ("polygon", "mask"))
            replacements.append((obj, pixels if same_geometry else None))
    for obj, pixels in replacements:
        if obj.get("mask"):
            window, values = _mask_pixels(root, obj)
            labels[window][values] = obj["class_id"] + 1
        else:
            labels[pixels if pixels is not None else _coverage(obj, width, height)] = (
                obj["class_id"] + 1
            )
    item["mask"] = data.store_label_map(root, labels)


def save(ws: Workspace, dataset_id: str, body: AnnotationSave) -> AnnotationRevision:
    dataset, _ = records(ws, dataset_id)
    with ws.lock:
        service.active_task(ws, dataset["parent_id"])
        _, annotation = records(ws, dataset_id)
        parent = require_head(annotation, body.base_revision)
        previous = read_revision(ws, parent)
        classes = review_classes(previous["classes"], read_spec(ws, dataset["parent_id"]))
        if body.expected_classes is not None and classes != body.expected_classes:
            raise UserError("标注需求类别已更新，请重新加载修订", "cv_class_mismatch", 409)
        image = image_row(manifest(ws, dataset), body.image_id)
        original = image_item(previous, body.image_id)
        item = deepcopy(original)
        by_id = {obj["id"]: obj for obj in objects(item)}
        edited = set()
        for change in body.edits:
            if change.id is not None and (change.id not in by_id or change.id in edited):
                raise UserError("对象不存在或重复修改", "cv_annotation_object_missing", 409)
            obj = _edit(image, by_id.get(change.id), change, classes, previous["task_type"])
            by_id[obj["id"]] = obj
            edited.add(obj["id"])
        item["objects"] = list(by_id.values())
        active = [obj for obj in by_id.values() if obj["review"] != "rejected"]
        if previous["task_type"] == "image_classification":
            if len(active) > 1:
                raise UserError("每张图像只能保留一个分类标签", "cv_annotation_class_count")
            item["label"] = active[0]["class_id"] if active else None
        item["reviewed_empty"] = body.reviewed_empty and not active
        if previous["task_type"] == "semantic_segmentation":
            rebuild_semantic_mask(ws.require(), image, original, item)
        options = previous.get("check_options", CHECK_DEFAULTS)
        issues = [
            issue for issue in previous.get("issues", []) if issue["image_id"] != body.image_id
        ]
        issues.extend(annotation_checks.check_image(image, item, options))
        # Keep candidate evidence for objects outside this review and for unresolved image-wide findings.
        for issue in previous.get("issues", []):
            if issue["image_id"] != body.image_id or not issue["code"].startswith("model_"):
                continue
            if issue.get("object_ids"):
                if not edited.intersection(issue["object_ids"]):
                    issues.append(issue)
            elif not body.acknowledge_predictions:
                issues.append(issue)
        items = [item if row["image_id"] == body.image_id else row for row in previous["items"]]
        if not any(row["image_id"] == body.image_id for row in items):
            items.append(item)
        document = revision_document(
            previous, parent, "human", "review", classes=classes, items=items, issues=issues
        )
        relative = f"annotations/{annotation['id']}/{uid()}.json"
        record = revision_record(
            document, relative, data.write_document(ws.require() / relative, document)
        )
        with ws.session() as session:
            row = session.get(Entity, annotation["id"])
            assert row is not None
            publish_revision(session, row, record)
        return AnnotationRevision.model_validate(record)


def validate_for_snapshot(document: dict, *, allow_imported_project_predictions: bool = False) -> None:
    active = [
        obj for item in document["items"] for obj in objects(item) if obj["review"] != "rejected"
    ]
    if not active:
        raise UserError("数据集没有有效标注，不能冻结快照", "cv_no_annotations", 409)
    # An original P1 project import can explicitly freeze saved model detections with provenance.
    if any(obj["review"] in {"unreviewed", "flagged"} and not (
        allow_imported_project_predictions and obj["source"] == "model" and obj["review"] == "unreviewed"
    ) for obj in active):
        raise UserError("还有待审核标注，不能冻结快照", "cv_annotation_review_required", 409)
    if any(issue["code"] in BLOCKING_ISSUES for issue in document.get("issues", [])):
        raise UserError("还有无效或越界几何，不能冻结快照", "cv_annotation_geometry_invalid", 409)


def accept_revision(ws: Workspace, dataset_id: str, revision: int) -> AnnotationHistory:
    service.root(ws)
    with ws.lock:
        dataset, annotation = records(ws, dataset_id)
        service.active_task(ws, dataset["parent_id"])
        validate_for_snapshot(read_revision(ws, entry(annotation, revision)))
        ws.update("annotation_set", annotation["id"], {"accepted_revision": revision})
        return history(ws, dataset_id)
