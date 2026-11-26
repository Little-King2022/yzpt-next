"""Import supervised SAM 3 proposals into the workshop's annotation format."""

from __future__ import annotations

from pathlib import Path

from shapely import make_valid
from shapely.geometry import Polygon

from ..core import UserError, inside, uid
from . import annotation_checks, annotations, dataset


def _polygon(points: list, bbox: list) -> list:
    polygon = Polygon(points)
    if polygon.is_valid and polygon.area > 0:
        return points
    fixed = make_valid(polygon)
    if isinstance(fixed, Polygon) and fixed.area > 0:
        return [list(point) for point in fixed.exterior.coords[:-1]]
    x, y, w, h = bbox
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def import_proposals(
    root: Path, manifest: dict, previous: dict, results: dict, mode: str, *, cancel
) -> tuple[list[dict], int, set[str]]:
    by_id = {item["image_id"]: item for item in previous["items"]}
    items = []
    count = 0
    changed = set()
    for image in manifest["images"]:
        if cancel.is_set():
            raise UserError("已取消", "cancelled")
        identifier = image["id"]
        existing = by_id.get(identifier, {"image_id": identifier, "objects": []})
        objects = {obj["id"]: obj for obj in annotations.objects(existing)}
        proposals = results.get(identifier, [])
        if not proposals:
            items.append(existing)
            continue
        active = [obj for obj in objects.values() if obj["review"] != "rejected"]
        # Keep manual edits and existing imports. Reruns cannot pile near-identical proposals onto them.
        for row in sorted(proposals, key=lambda proposal: proposal["score"], reverse=True):
            if cancel.is_set():
                raise UserError("已取消", "cancelled")
            bbox = row["bbox"]
            polygon = _polygon(row["polygon"], bbox)
            obj = {
                "id": row.get("refines") or uid(),
                "bbox": bbox,
                "class_id": row["class_id"],
                "source": "sam3",
                "review": "unreviewed",
                "score": row["score"],
            }
            if manifest["task_type"] != "object_detection" or mode == "refine":
                obj["polygon"] = polygon
            shape = annotation_checks.geometry(obj)
            if mode == "prelabel" and any(
                old["class_id"] == obj["class_id"]
                and other is not None
                and other.is_valid
                and annotation_checks.iou(shape, other) >= 0.8
                for old in active
                if (other := annotation_checks.geometry(old)) is not None
            ):
                continue
            path, digest = dataset.store_blob(root, inside(root, row["path"]))
            obj["mask"] = {"blob": path, "sha256": digest, "origin": bbox[:2], "area": row["area"]}
            objects[obj["id"]] = obj
            active.append(obj)
            count += 1
            changed.add(identifier)
        if identifier not in changed:
            items.append(existing)
            continue
        item = existing | {"objects": list(objects.values()), "reviewed_empty": False}
        if manifest["task_type"] == "semantic_segmentation":
            annotations.rebuild_semantic_mask(root, image, existing, item)
        items.append(item)
    return items, count, changed
