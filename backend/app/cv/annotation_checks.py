"""Geometry and prediction findings for a frozen annotation revision."""

from __future__ import annotations

from collections.abc import Iterator

from shapely import STRtree
from shapely.geometry import Polygon, box
from shapely.geometry.base import BaseGeometry


def geometry(obj: dict) -> BaseGeometry | None:
    if points := obj.get("polygon"):
        return Polygon(points) if len(points) >= 3 else None
    if bbox := obj.get("bbox"):
        x, y, w, h = bbox
        if w > 0 and h > 0:
            return box(x, y, x + w, y + h)
    return None


def iou(left: BaseGeometry, right: BaseGeometry) -> float:
    intersection = left.intersection(right).area
    union = left.area + right.area - intersection
    return intersection / union if union else 0


def check_image(image: dict, item: dict, options: dict) -> Iterator[dict]:
    image_id = image["id"]
    objects = [obj for obj in item.get("objects", []) if obj["review"] != "rejected"]
    if not objects and item.get("label") is None and not item.get("reviewed_empty"):
        yield {"image_id": image_id, "code": "empty"}
    shapes, valid = [], []
    for obj in objects:
        if obj.get("bbox") is None and obj.get("polygon") is None and item.get("label") is not None:
            continue
        issue = {"image_id": image_id, "object_ids": [obj["id"]], "class_id": obj["class_id"]}
        shape = geometry(obj)
        if shape is None or not shape.is_valid or shape.area == 0:
            yield issue | {
                "code": "invalid_polygon" if obj.get("polygon") is not None else "invalid_box"
            }
            continue
        x, y, right, bottom = shape.bounds
        if x < 0 or y < 0 or right > image["width"] or bottom > image["height"]:
            yield issue | {"code": "out_of_bounds"}
        if obj.get("mask", {}).get("area", shape.area) < options["min_area"]:
            yield issue | {"code": "tiny"}
        shapes.append(shape)
        valid.append(obj)
    if not shapes:
        return
    for left, right in zip(*STRtree(shapes).query(shapes, predicate="intersects"), strict=True):
        if left >= right or iou(shapes[left], shapes[right]) < options["duplicate_iou"]:
            continue
        first, second = valid[left], valid[right]
        yield {
            "image_id": image_id,
            "object_ids": [first["id"], second["id"]],
            "code": "duplicate"
            if first["class_id"] == second["class_id"]
            else "class_inconsistency",
        }


def disagreement(
    image: dict, item: dict, predictions: list[dict], threshold: float
) -> Iterator[dict]:
    """Match class-compatible regions one-to-one by descending IoU."""
    truth = [obj for obj in item.get("objects", []) if obj["review"] != "rejected"]
    left = [geometry(obj) for obj in truth]
    right = [geometry(obj) for obj in predictions]
    matches = []
    if right:
        tree = STRtree(right)
        for index, shape in enumerate(left):
            if shape is None or not shape.is_valid:
                continue
            for other in tree.query(shape, predicate="intersects"):
                if truth[index]["class_id"] == predictions[other]["class_id"]:
                    overlap = iou(shape, right[other])
                    if overlap >= threshold:
                        matches.append((overlap, index, other))
    matched_left, matched_right = set(), set()
    for _, label, prediction in sorted(matches, reverse=True):
        if label not in matched_left and prediction not in matched_right:
            matched_left.add(label)
            matched_right.add(prediction)
    for index, obj in enumerate(truth):
        if index not in matched_left:
            yield {
                "code": "model_miss",
                "image_id": image["id"],
                "object_ids": [obj["id"]],
                "class_id": obj["class_id"],
                "bbox": obj.get("bbox"),
            }
    for index, obj in enumerate(predictions):
        if index not in matched_right:
            yield {
                "code": "model_false_positive",
                "image_id": image["id"],
                "class_id": obj["class_id"],
                "bbox": obj["bbox"],
                "score": obj["score"],
            }
