"""Validation and evaluation visual prediction previews for the model workshop conversation stream.

Training previews strictly read the validation (`val`) subset and never touch the locked `test`
subset. Evaluation previews operate only on already-recorded `cv_evaluation` entities.

Performance architecture:
- Immutable snapshot/split documents and round-robin group pools are memoized in memory (`lru_cache`).
- ONNX Runtime sessions are memoized by `(onnx_path, sha256)` so sample paging never reloads weights.
- Per-image model predictions are persisted in `previews/cache.json` (+ `{image_id}.png` masks) so
  each image is inferred at most once.
- Rendered overlay/comparison JPEGs (both thumbnail and full resolution) are persisted under
  `previews/rendered/` and generated with OpenCV SIMD resize + libjpeg-turbo encoding.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import deque
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import uuid4

import cv2
import numpy as np
from pydantic import BaseModel, Field

from ..core import UserError
from ..db import Workspace
from .dataset import read_document, semantic_label_map
from .preview import FULL_PREVIEW_SIZE, PALETTE, PREVIEW_SIZE

PreviewMode = Literal["prediction", "truth", "raw"]
DEFAULT_PAGE_SIZE = 4
MAX_PAGE_SIZE = 12
_CACHE_LOCK = threading.Lock()


class EffectPreviewSample(BaseModel):
    image_id: str
    file: str
    group: str = ""
    kind: Literal["sample", "failure"] = "sample"
    iou: float | None = None
    truth_count: int | None = None
    predicted_count: int | None = None
    truth_coverage: float | None = None
    predicted_coverage: float | None = None
    truth_label: str | None = None
    predicted_label: str | None = None
    confidence: float | None = None
    preview_url: str


class EffectPreviewSet(BaseModel):
    subset: Literal["val", "test"]
    task_type: str
    classes: list[str]
    epoch: int | None = None
    source: Literal["live", "onnx"] | None = None
    total: int = 0
    offset: int = 0
    samples: list[EffectPreviewSample] = Field(default_factory=list)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _atomic_write_json(path: Path, payload: dict) -> None:
    _atomic_write_bytes(path, json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _atomic_write_png(path: Path, mask: np.ndarray) -> None:
    ok, encoded = cv2.imencode(".png", mask.astype(np.uint8))
    if ok:
        _atomic_write_bytes(path, encoded.tobytes())


def _interleave_by_group(images: list[dict]) -> list[dict]:
    """Order images round-robin across groups so every page of samples spans distinct groups."""
    if len(images) <= 1:
        return list(images)
    by_group: dict[str, deque[dict]] = {}
    for image in images:
        group = str((image.get("groups") or {}).get("group", ""))
        by_group.setdefault(group, deque()).append(image)
    queues = deque(q for q in by_group.values() if q)
    ordered: list[dict] = []
    while queues:
        current = queues.popleft()
        ordered.append(current.popleft())
        if current:
            queues.append(current)
    return ordered


@lru_cache(maxsize=8)
def _cached_snapshot_index(
    snap_path: str, snap_sha: str, split_path: str, split_sha: str
) -> tuple[dict, dict, dict[str, dict], list[dict], list[dict]]:
    snapshot = read_document(Path(snap_path), snap_sha)
    split = read_document(Path(split_path), split_sha)
    images = snapshot.get("images", [])
    by_id = {str(img["id"]): img for img in images}
    assignment = split.get("assignment", {})
    val_pool = _interleave_by_group([img for img in images if assignment.get(img["id"]) == "val"])
    test_pool = _interleave_by_group([img for img in images if assignment.get(img["id"]) == "test"])
    return snapshot, split, by_id, val_pool, test_pool


def _load_indexed(
    ws: Workspace, snapshot_id: str, split_id: str
) -> tuple[dict, dict, dict[str, dict], list[dict], list[dict]]:
    root = ws.require()
    snap_rec = ws.get("cv_snapshot", snapshot_id)["data"]
    split_rec = ws.get("cv_split", split_id)["data"]
    return _cached_snapshot_index(
        str(root / snap_rec["path_rel"]),
        str(snap_rec["sha256"]),
        str(root / split_rec["path_rel"]),
        str(split_rec["sha256"]),
    )


@lru_cache(maxsize=4)
def _cached_onnx_session(onnx_path: str, onnx_sha: str):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(onnx_path, sess_options=options, providers=["CPUExecutionProvider"])
    return session, session.get_inputs()[0].name


@lru_cache(maxsize=32)
def _cached_source_bgr(blob_path: str, sha256: str) -> np.ndarray:
    del sha256  # Part of cache key so distinct immutable blobs never collide.
    bgr = cv2.imdecode(np.fromfile(blob_path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise UserError("预览图像无法读取", "cv_sample_unreadable", 422)
    return bgr


def _semantic_iou_and_coverage(pred: np.ndarray, truth: np.ndarray) -> tuple[float, float, float]:
    fg_pred = pred > 0
    fg_truth = truth > 0
    inter = int((fg_pred & fg_truth).sum())
    union = int((fg_pred | fg_truth).sum())
    iou = 1.0 if union == 0 else inter / union
    total = max(1, truth.size)
    return (
        round(float(iou), 4),
        round(100.0 * float(fg_truth.sum()) / total, 2),
        round(100.0 * float(fg_pred.sum()) / total, 2),
    )


def _read_prediction_cache(preview_dir: Path, version_key: str) -> dict[str, dict]:
    cache_path = preview_dir / "cache.json"
    if not cache_path.is_file():
        return {}
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    if payload.get("version") != version_key or not isinstance(payload.get("items"), dict):
        return {}
    return payload["items"]


def _write_prediction_cache(preview_dir: Path, version_key: str, items: dict[str, dict]) -> None:
    _atomic_write_json(preview_dir / "cache.json", {"schema": "yzpt.cv.preview-cache/1", "version": version_key, "items": items})


def _ensure_onnx_predictions(
    root: Path,
    preview_dir: Path,
    candidate: dict,
    snapshot: dict,
    selected: list[dict],
    *,
    failure_ids: set[str] | None = None,
    existing_pred_dir: Path | None = None,
) -> list[dict] | None:
    from ..legacy_models.inference import (
        classification_tensor,
        decode,
        nms,
        semantic_classes,
        semantic_tensor,
    )
    from ..phenotyping.detection import letterbox

    onnx_path = root / str(candidate["onnx_rel"])
    if not onnx_path.is_file() or not selected:
        return None
    task_type = str(candidate["task_type"])
    if task_type == "instance_segmentation":
        return None

    classes = [str(c) for c in snapshot.get("classes", [])]
    onnx_sha = str(candidate.get("onnx_sha256") or onnx_path.stat().st_mtime_ns)
    version_key = f"onnx:{onnx_sha}"
    failure_ids = failure_ids or set()

    with _CACHE_LOCK:
        cached_items = _read_prediction_cache(preview_dir, version_key)
        missing = [
            img
            for img in selected
            if str(img["id"]) not in cached_items
            or (
                task_type == "semantic_segmentation"
                and not (preview_dir / f"{img['id']}.png").is_file()
            )
        ]

    if missing:
        session: object | None = None
        input_name = ""
        size = int((candidate.get("input_size") or [640])[0])
        preprocessing = dict(candidate.get("preprocessing") or {"size": size})
        computed: dict[str, dict] = {}

        for image in missing:
            image_id = str(image["id"])
            blob_path = root / str(image["blob"])
            if not blob_path.is_file():
                continue
            bgr = _cached_source_bgr(str(blob_path), str(image.get("sha256", "")))
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            height, width = rgb.shape[:2]
            entry: dict = {"image_id": image_id}

            if task_type == "semantic_segmentation":
                saved_mask = existing_pred_dir / f"{image_id}.png" if existing_pred_dir else None
                if saved_mask is not None and saved_mask.is_file():
                    pred = cv2.imdecode(np.fromfile(str(saved_mask), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
                    pred = pred if pred.ndim == 2 else pred[..., 0]
                else:
                    if session is None:
                        session, input_name = _cached_onnx_session(str(onnx_path), onnx_sha)
                    logits = session.run(None, {input_name: semantic_tensor(rgb, preprocessing)})[0][0]  # type: ignore[attr-defined]
                    pred = semantic_classes(logits, width, height)
                _atomic_write_png(preview_dir / f"{image_id}.png", pred)
                truth = semantic_label_map(root, image)
                iou, truth_cov, pred_cov = _semantic_iou_and_coverage(pred, truth)
                entry.update(iou=iou, truth_coverage=truth_cov, predicted_coverage=pred_cov)
            elif task_type == "object_detection":
                if session is None:
                    session, input_name = _cached_onnx_session(str(onnx_path), onnx_sha)
                blob, ratio, dx, dy = letterbox(rgb, size)
                output = session.run(None, {input_name: blob})[0]  # type: ignore[attr-defined]
                rows = nms(
                    decode(output, classes, ratio, dx, dy, width, height, 0.25, candidate.get("output_format")),
                    0.25,
                    0.7,
                )
                entry.update(
                    truth_count=len(image.get("objects", [])),
                    predicted_count=len(rows),
                    boxes=[[round(float(v), 2) for v in item["box"]] for item in rows],
                    classes=[int(item["class_id"]) for item in rows],
                    scores=[round(float(item["confidence"]), 4) for item in rows],
                )
            elif task_type == "image_classification":
                if session is None:
                    session, input_name = _cached_onnx_session(str(onnx_path), onnx_sha)
                logits = np.asarray(
                    session.run(None, {input_name: classification_tensor(rgb, preprocessing)})[0]  # type: ignore[attr-defined]
                ).reshape(-1)
                shifted = np.exp(logits - np.max(logits))
                probs = shifted / max(float(shifted.sum()), 1e-12)
                pred_idx = int(probs.argmax())
                truth_idx = image.get("label")
                entry.update(
                    truth_label=classes[truth_idx]
                    if isinstance(truth_idx, int) and 0 <= truth_idx < len(classes)
                    else None,
                    predicted_label=classes[pred_idx] if 0 <= pred_idx < len(classes) else str(pred_idx),
                    confidence=round(float(probs[pred_idx]), 4),
                )
            computed[image_id] = entry

        with _CACHE_LOCK:
            cached_items = _read_prediction_cache(preview_dir, version_key)
            cached_items.update(computed)
            _write_prediction_cache(preview_dir, version_key, cached_items)

    results: list[dict] = []
    for image in selected:
        image_id = str(image["id"])
        item = cached_items.get(image_id)
        if item is not None:
            results.append({**item, "kind": "failure" if image_id in failure_ids else "sample"})
    return results


def _slice_cyclic(pool: list[dict], offset: int, limit: int) -> tuple[list[dict], int]:
    total = len(pool)
    if total == 0:
        return [], 0
    normalized = offset % total
    count = min(max(1, min(limit, MAX_PAGE_SIZE)), total)
    return [pool[(normalized + i) % total] for i in range(count)], normalized


def _format_samples(
    samples_raw: list[dict],
    by_id: dict[str, dict],
    snapshot: dict,
    url_prefix: str,
) -> list[EffectPreviewSample]:
    task_type = str(snapshot.get("task_type", ""))
    classes = [str(c) for c in snapshot.get("classes", [])]
    formatted: list[EffectPreviewSample] = []
    for raw in samples_raw:
        image_id = str(raw.get("image_id", ""))
        image = by_id.get(image_id)
        if image is None:
            continue
        truth_count = raw.get("truth_count")
        if truth_count is None and task_type in {"object_detection", "instance_segmentation"}:
            truth_count = len(image.get("objects", []))
        truth_label = raw.get("truth_label")
        if truth_label is None and task_type == "image_classification":
            idx = image.get("label")
            if isinstance(idx, int) and 0 <= idx < len(classes):
                truth_label = classes[idx]
        formatted.append(
            EffectPreviewSample(
                image_id=image_id,
                file=str(image.get("file", image_id)),
                group=str((image.get("groups") or {}).get("group", "")),
                kind="failure" if raw.get("kind") == "failure" else "sample",
                iou=raw.get("iou"),
                truth_count=truth_count,
                predicted_count=raw.get("predicted_count"),
                truth_coverage=raw.get("truth_coverage"),
                predicted_coverage=raw.get("predicted_coverage"),
                truth_label=truth_label,
                predicted_label=raw.get("predicted_label"),
                confidence=raw.get("confidence"),
                preview_url=f"{url_prefix}/{image_id}.jpg",
            )
        )
    return formatted


def _resize_bgr_fit(bgr: np.ndarray, max_size: tuple[int, int]) -> np.ndarray:
    height, width = bgr.shape[:2]
    max_w, max_h = max_size
    scale = min(max_w / max(1, width), max_h / max(1, height), 1.0)
    if scale >= 1.0:
        return bgr.copy()
    new_w = max(1, round(width * scale))
    new_h = max(1, round(height * scale))
    return cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)


def _draw_semantic_bgr(bgr: np.ndarray, label_map: np.ndarray) -> np.ndarray:
    height, width = bgr.shape[:2]
    if label_map.shape[:2] != (height, width):
        label_map = cv2.resize(label_map, (width, height), interpolation=cv2.INTER_NEAREST)
    out = bgr.astype(np.float32)
    classes = [int(c) for c in np.unique(label_map) if c > 0]
    for cls_value in classes:
        r, g, b = PALETTE[(cls_value - 1) % len(PALETTE)]
        color_bgr = np.array([b, g, r], dtype=np.float32)
        region = label_map == cls_value
        out[region] = out[region] * 0.56 + color_bgr * 0.44
    result = np.clip(out, 0, 255).astype(np.uint8)
    for cls_value in classes:
        r, g, b = PALETTE[(cls_value - 1) % len(PALETTE)]
        binary = ((label_map == cls_value).astype(np.uint8)) * 255
        contours, _ = cv2.findContours(binary, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            cv2.drawContours(result, contours, -1, (b, g, r), thickness=2, lineType=cv2.LINE_AA)
    return result


def _draw_objects_bgr(
    bgr: np.ndarray,
    original_size: tuple[int, int],
    task_type: str,
    boxes: list[list[float]],
    polygons: list[list[list[float]] | None],
    class_ids: list[int],
) -> np.ndarray:
    height, width = bgr.shape[:2]
    sx = width / max(1, original_size[0])
    sy = height / max(1, original_size[1])
    stroke = max(2, round(min(sx, sy) * 2))
    out = bgr.copy()
    overlay = bgr.copy()
    has_fill = False
    drawn_polys: list[tuple[np.ndarray, tuple[int, int, int]]] = []

    for idx, class_id in enumerate(class_ids):
        r, g, b = PALETTE[class_id % len(PALETTE)]
        bgr_color = (b, g, r)
        poly = polygons[idx] if idx < len(polygons) else None
        if isinstance(poly, list) and len(poly) >= 3 and task_type in {"instance_segmentation", "semantic_segmentation"}:
            pts = np.array([[round(float(p[0]) * sx), round(float(p[1]) * sy)] for p in poly if len(p) >= 2], dtype=np.int32)
            if len(pts) >= 3:
                cv2.fillPoly(overlay, [pts], bgr_color)
                drawn_polys.append((pts, bgr_color))
                has_fill = True
                continue
        if idx < len(boxes) and len(boxes[idx]) >= 4:
            x, y, w, h = (float(v) for v in boxes[idx][:4])
            p1 = (round(x * sx), round(y * sy))
            p2 = (round((x + w) * sx), round((y + h) * sy))
            cv2.rectangle(out, p1, p2, bgr_color, thickness=stroke, lineType=cv2.LINE_AA)

    if has_fill:
        out = cv2.addWeighted(overlay, 0.36, out, 0.64, 0)
        for pts, bgr_color in drawn_polys:
            cv2.polylines(out, [pts], True, bgr_color, thickness=stroke, lineType=cv2.LINE_AA)
    return out


def _render_cached_jpeg(
    root: Path,
    preview_dir: Path,
    version_tag: str,
    sample: dict | None,
    image: dict,
    task_type: str,
    *,
    mode: PreviewMode,
    full: bool,
) -> tuple[bytes, str]:
    sample_sig = json.dumps(sample or {}, sort_keys=True, separators=(",", ":")) if mode == "prediction" else mode
    digest = hashlib.sha256(
        f"{image.get('sha256', '')}:{version_tag}:{sample_sig}:{mode}:{int(full)}".encode()
    ).hexdigest()
    cache_file = preview_dir / "rendered" / f"{digest[:28]}.jpg"
    if cache_file.is_file():
        return cache_file.read_bytes(), digest

    blob_path = root / str(image["blob"])
    source_bgr = _cached_source_bgr(str(blob_path), str(image.get("sha256", "")))
    orig_h, orig_w = source_bgr.shape[:2]
    canvas = _resize_bgr_fit(source_bgr, FULL_PREVIEW_SIZE if full else PREVIEW_SIZE)

    if mode == "truth":
        if task_type == "semantic_segmentation":
            canvas = _draw_semantic_bgr(canvas, semantic_label_map(root, image))
        elif task_type in {"object_detection", "instance_segmentation"}:
            objs = [o for o in image.get("objects", []) if o.get("review") != "rejected"]
            canvas = _draw_objects_bgr(
                canvas,
                (orig_w, orig_h),
                task_type,
                [o.get("bbox", []) for o in objs],
                [o.get("polygon") for o in objs],
                [int(o.get("class_id", 0)) for o in objs],
            )
    elif mode == "prediction":
        if sample is None:
            raise UserError("预览尚未生成", "cv_preview_missing", 404)
        if task_type == "semantic_segmentation":
            mask_path = preview_dir / f"{image['id']}.png"
            if mask_path.is_file():
                pred = cv2.imdecode(np.fromfile(str(mask_path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
                if pred is not None:
                    canvas = _draw_semantic_bgr(canvas, pred if pred.ndim == 2 else pred[..., 0])
        elif task_type in {"object_detection", "instance_segmentation"}:
            boxes = sample.get("boxes") or []
            polygons = sample.get("polygons") or [None] * len(boxes)
            classes = [int(c) for c in (sample.get("classes") or [0] * max(len(boxes), len(polygons)))]
            canvas = _draw_objects_bgr(canvas, (orig_w, orig_h), task_type, boxes, polygons, classes)

    ok, encoded = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 90 if full else 85])
    if not ok:
        raise UserError("预览编码失败", "cv_sample_unreadable", 500)
    jpeg_bytes = encoded.tobytes()
    _atomic_write_bytes(cache_file, jpeg_bytes)
    return jpeg_bytes, digest


def _prewarm_thumbnails(
    root: Path,
    preview_dir: Path,
    version_tag: str,
    samples_raw: list[dict],
    by_id: dict[str, dict],
    task_type: str,
) -> None:
    for sample in samples_raw:
        image = by_id.get(str(sample.get("image_id", "")))
        if image is None:
            continue
        try:
            _render_cached_jpeg(root, preview_dir, version_tag, sample, image, task_type, mode="prediction", full=False)
        except Exception:  # noqa: BLE001
            pass


def _latest_candidate_for_run(ws: Workspace, task_id: str, training_run_id: str) -> dict | None:
    candidates = [
        c["data"] | {"id": c["id"]}
        for c in ws.list("cv_candidate", task_id)
        if c["data"].get("training_run_id") == training_run_id
    ]
    return candidates[-1] if candidates else None


def _read_live_manifest(preview_dir: Path, split: dict) -> dict | None:
    manifest_path = preview_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not isinstance(manifest.get("samples"), list):
        return None
    valid = [
        s for s in manifest["samples"] if split["assignment"].get(str(s.get("image_id", ""))) == "val"
    ]
    return {**manifest, "samples": valid}


def training_previews(
    ws: Workspace, training_run_id: str, *, offset: int = 0, limit: int = DEFAULT_PAGE_SIZE
) -> EffectPreviewSet:
    run = ws.get("cv_training_run", training_run_id)
    root = ws.require()
    snapshot, split, by_id, val_pool, _test_pool = _load_indexed(
        ws, str(run["data"]["snapshot_id"]), str(run["data"]["split_id"])
    )
    task_type = str(snapshot.get("task_type", ""))
    classes = [str(c) for c in snapshot.get("classes", [])]
    preview_dir = root / str(run["data"]["run_rel"]) / "previews"
    url_prefix = f"/api/v1/cv/training/{training_run_id}/previews"

    candidate = _latest_candidate_for_run(ws, str(run["parent_id"]), training_run_id)
    if candidate is not None and (root / str(candidate["onnx_rel"])).is_file() and task_type != "instance_segmentation":
        selected, norm_offset = _slice_cyclic(val_pool, offset, limit)
        samples_raw = _ensure_onnx_predictions(root, preview_dir, candidate, snapshot, selected) or []
        epoch = candidate.get("completed_epoch") or candidate.get("epochs")
        version_tag = f"onnx:{candidate.get('onnx_sha256', '')}"
        _prewarm_thumbnails(root, preview_dir, version_tag, samples_raw, by_id, task_type)
        return EffectPreviewSet(
            subset="val",
            task_type=task_type,
            classes=classes,
            epoch=epoch,
            source="onnx",
            total=len(val_pool),
            offset=norm_offset,
            samples=_format_samples(samples_raw, by_id, snapshot, url_prefix),
        )

    live = _read_live_manifest(preview_dir, split)
    if live and live["samples"]:
        live_samples = live["samples"]
        total = len(live_samples)
        norm_offset = offset % total
        count = min(max(1, min(limit, MAX_PAGE_SIZE)), total)
        page = [live_samples[(norm_offset + i) % total] for i in range(count)]
        epoch = live.get("epoch")
        _prewarm_thumbnails(root, preview_dir, f"live:{epoch}", page, by_id, task_type)
        return EffectPreviewSet(
            subset="val",
            task_type=task_type,
            classes=classes,
            epoch=epoch,
            source="live",
            total=total,
            offset=norm_offset,
            samples=_format_samples(page, by_id, snapshot, url_prefix),
        )

    return EffectPreviewSet(subset="val", task_type=task_type, classes=classes)


def _evaluation_pool(test_pool: list[dict], by_id: dict[str, dict], evaluation_data: dict) -> tuple[list[dict], set[str]]:
    failures = [
        str(item["image_id"])
        for item in evaluation_data.get("failures", [])
        if str(item.get("image_id")) in by_id
    ]
    failure_set = set(failures)
    top_failures = failures[:2]
    top_failure_set = set(top_failures)
    regular = [img for img in test_pool if str(img["id"]) not in top_failure_set]
    head = regular[:2]
    tail = regular[2:]
    ordered = [*head, *[by_id[fid] for fid in top_failures], *tail]
    return ordered, failure_set


def evaluation_previews(
    ws: Workspace, evaluation_id: str, *, offset: int = 0, limit: int = DEFAULT_PAGE_SIZE
) -> EffectPreviewSet:
    evaluation = ws.get("cv_evaluation", evaluation_id)
    candidate_rec = ws.get("cv_candidate", str(evaluation["data"]["candidate_id"]))
    candidate = candidate_rec["data"] | {"id": candidate_rec["id"]}
    root = ws.require()
    snapshot, _split, by_id, _val_pool, test_pool = _load_indexed(
        ws, str(candidate["snapshot_id"]), str(evaluation["data"]["split_id"])
    )
    task_type = str(snapshot.get("task_type", ""))
    classes = [str(c) for c in snapshot.get("classes", [])]
    eval_dir = root / "runs" / str(candidate["training_run_id"]) / "evaluations" / evaluation_id
    preview_dir = eval_dir / "previews"
    url_prefix = f"/api/v1/cv/evaluations/{evaluation_id}/previews"

    ordered_pool, failure_set = _evaluation_pool(test_pool, by_id, evaluation["data"])
    selected, norm_offset = _slice_cyclic(ordered_pool, offset, limit)
    samples_raw = (
        _ensure_onnx_predictions(
            root,
            preview_dir,
            candidate,
            snapshot,
            selected,
            failure_ids=failure_set,
            existing_pred_dir=eval_dir / "predictions",
        )
        or []
    )
    version_tag = f"onnx:{candidate.get('onnx_sha256', '')}"
    _prewarm_thumbnails(root, preview_dir, version_tag, samples_raw, by_id, task_type)
    return EffectPreviewSet(
        subset="test",
        task_type=task_type,
        classes=classes,
        epoch=candidate.get("completed_epoch") or candidate.get("epochs"),
        source="onnx" if samples_raw else None,
        total=len(ordered_pool) if samples_raw else 0,
        offset=norm_offset,
        samples=_format_samples(samples_raw, by_id, snapshot, url_prefix),
    )


def render_training_preview(
    ws: Workspace,
    training_run_id: str,
    image_id: str,
    *,
    mode: PreviewMode = "prediction",
    full: bool = False,
) -> tuple[bytes, str]:
    run = ws.get("cv_training_run", training_run_id)
    root = ws.require()
    snapshot, split, by_id, _val_pool, _test_pool = _load_indexed(
        ws, str(run["data"]["snapshot_id"]), str(run["data"]["split_id"])
    )
    if split["assignment"].get(image_id) != "val":
        raise UserError("仅允许预览验证集样本", "cv_preview_forbidden", 403)
    image = by_id.get(image_id)
    if image is None:
        raise UserError("快照样本不存在", "cv_preview_missing", 404)
    task_type = str(snapshot.get("task_type", ""))
    preview_dir = root / str(run["data"]["run_rel"]) / "previews"

    candidate = _latest_candidate_for_run(ws, str(run["parent_id"]), training_run_id)
    if candidate is not None and (root / str(candidate["onnx_rel"])).is_file() and task_type != "instance_segmentation":
        version_tag = f"onnx:{candidate.get('onnx_sha256', '')}"
        sample: dict | None = None
        if mode == "prediction":
            items = _ensure_onnx_predictions(root, preview_dir, candidate, snapshot, [image]) or []
            sample = items[0] if items else None
        return _render_cached_jpeg(root, preview_dir, version_tag, sample, image, task_type, mode=mode, full=full)

    live = _read_live_manifest(preview_dir, split)
    if live is None:
        raise UserError("预览尚未生成", "cv_preview_missing", 404)
    sample = next((s for s in live["samples"] if str(s.get("image_id")) == image_id), None)
    if sample is None:
        raise UserError("预览样本不存在", "cv_preview_missing", 404)
    return _render_cached_jpeg(
        root, preview_dir, f"live:{live.get('epoch')}", sample, image, task_type, mode=mode, full=full
    )


def render_evaluation_preview(
    ws: Workspace,
    evaluation_id: str,
    image_id: str,
    *,
    mode: PreviewMode = "prediction",
    full: bool = False,
) -> tuple[bytes, str]:
    evaluation = ws.get("cv_evaluation", evaluation_id)
    candidate_rec = ws.get("cv_candidate", str(evaluation["data"]["candidate_id"]))
    candidate = candidate_rec["data"] | {"id": candidate_rec["id"]}
    root = ws.require()
    snapshot, split, by_id, _val_pool, _test_pool = _load_indexed(
        ws, str(candidate["snapshot_id"]), str(evaluation["data"]["split_id"])
    )
    if split["assignment"].get(image_id) != "test":
        raise UserError("预览样本不属于当前测试集", "cv_preview_forbidden", 403)
    image = by_id.get(image_id)
    if image is None:
        raise UserError("快照样本不存在", "cv_preview_missing", 404)
    task_type = str(snapshot.get("task_type", ""))
    eval_dir = root / "runs" / str(candidate["training_run_id"]) / "evaluations" / evaluation_id
    preview_dir = eval_dir / "previews"
    version_tag = f"onnx:{candidate.get('onnx_sha256', '')}"
    sample: dict | None = None
    if mode == "prediction":
        items = (
            _ensure_onnx_predictions(
                root,
                preview_dir,
                candidate,
                snapshot,
                [image],
                existing_pred_dir=eval_dir / "predictions",
            )
            or []
        )
        sample = items[0] if items else None
    return _render_cached_jpeg(root, preview_dir, version_tag, sample, image, task_type, mode=mode, full=full)
