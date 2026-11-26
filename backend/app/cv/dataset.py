"""CV dataset import, content-addressed freezing, snapshots, grouped splits and YOLO export.

Internal formats (JSON, written once and addressed by their SHA-256):

* dataset manifest ``yzpt.cv.dataset/1``: images with blob reference, size and group keys;
* annotation revision ``yzpt.cv.annotations/1``: objects per image (bbox in pixels, optional
  polygon) or one class label, each with ``source`` and ``review`` state;
* snapshot ``yzpt.cv.snapshot/1``: images joined with one annotation revision;
* split ``yzpt.cv.split/1``: image assignment to train/val/test with the group key used.

Blobs are copied, never linked, so later edits of a source file cannot change frozen content.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable, Literal

import cv2
import numpy as np

from ..core import UserError

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
SPLIT_NAMES = {"train": "train", "val": "val", "valid": "val", "validation": "val", "test": "test"}
TaskType = Literal[
    "object_detection", "instance_segmentation", "semantic_segmentation", "image_classification",
]
YOLO_TASK = {"object_detection": "detect", "instance_segmentation": "segment",
             "image_classification": "classify"}
REPARSE_POINT = 0x400


def _is_link(path: Path) -> bool:
    try:
        stat = path.lstat()
    except OSError:
        return False
    return path.is_symlink() or bool(getattr(stat, "st_file_attributes", 0) & REPARSE_POINT)


def _source_root(root: Path) -> Path:
    if _is_link(root):
        raise UserError("数据集目录不能是符号链接或联接点", "cv_source_link", 403)
    try:
        resolved = root.resolve(strict=True)
    except OSError as error:
        raise UserError("数据集目录不存在或不可访问", "cv_source_missing", 404) from error
    if not resolved.is_dir():
        raise UserError("数据集目录不存在", "cv_source_missing", 404)
    return resolved


def _source_file(root: Path, path: Path) -> Path:
    """Resolve one source file without following links or escaping the authorized root."""
    root = root.resolve()
    try:
        lexical = path.absolute()
        relative = lexical.relative_to(root)
    except ValueError as error:
        raise UserError("数据文件超出授权目录", "cv_source_outside_root", 403) from error
    cursor = root
    for part in relative.parts:
        cursor /= part
        if _is_link(cursor):
            raise UserError(f"数据目录包含链接：{relative.as_posix()}", "cv_source_link", 403)
    try:
        resolved = lexical.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as error:
        raise UserError("数据文件超出授权目录或不可访问", "cv_source_outside_root", 403) from error
    if not resolved.is_file():
        raise UserError("数据文件不存在或不可读取", "cv_source_missing", 404)
    return resolved


def _source_files(root: Path) -> list[Path]:
    """Enumerate a source tree without traversing directory links or junctions."""
    result: list[Path] = []
    for current, directories, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in directories:
            child = current_path / name
            if _is_link(child):
                raise UserError(f"数据目录包含链接：{child.relative_to(root).as_posix()}",
                                "cv_source_link", 403)
        for name in filenames:
            result.append(_source_file(root, current_path / name))
    return result


def canonical(document: dict) -> bytes:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def write_document(path: Path, document: dict) -> str:
    """Write once; return the content digest of the canonical encoding."""
    data = canonical(document)
    digest = hashlib.sha256(data).hexdigest()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)
    return digest


def read_document(path: Path, expected_sha256: str | None = None) -> dict:
    data = path.read_bytes()
    if expected_sha256 and hashlib.sha256(data).hexdigest() != expected_sha256:
        raise UserError("数据清单校验值不匹配", "cv_manifest_hash_mismatch", 409)
    return json.loads(data)


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def store_blob(root: Path, source: Path) -> tuple[str, str]:
    """Copy into ``blobs/sha256``; returns (relative path, digest). Idempotent per content."""
    digest = file_digest(source)
    relative = f"blobs/sha256/{digest[:2]}/{digest}{source.suffix.lower()}"
    target = root / relative
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as stream:
            temporary = Path(stream.name)
        try:
            shutil.copyfile(source, temporary)
            if file_digest(temporary) != digest:
                raise UserError(f"文件在复制时发生变化：{source.name}", "cv_source_changed")
            _publish_blob(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return relative, digest


def _publish_blob(temporary: Path, target: Path) -> None:
    try:
        temporary.replace(target)
    except PermissionError:
        # On Windows another worker can already be reading the identical target.
        if not target.is_file():
            raise


def image_size(path: Path) -> tuple[int, int]:
    from PIL import Image

    try:
        with Image.open(path) as picture:
            return int(picture.width), int(picture.height)
    except Image.DecompressionBombError:
        import rasterio

        try:
            with rasterio.open(path) as picture:
                return picture.width, picture.height
        except rasterio.errors.RasterioError as error:
            raise UserError(f"无法读取图像：{path.name}", "cv_invalid_image") from error
    except Exception as error:
        raise UserError(f"无法读取图像：{path.name}", "cv_invalid_image") from error


def _images(directory: Path) -> list[Path]:
    paths = sorted(path for path in _source_files(directory)
                   if path.suffix.lower() in IMAGE_SUFFIXES
                   and not any(part.startswith(".") for part in path.relative_to(directory).parts))
    return paths


def _unlabelled_images(root: Path) -> list[Path]:
    return [path for path in _images(root) if not {"masks", "labels", "annotations"}.intersection(
        part.lower() for part in path.relative_to(root).parts[:-1])]


def _source_split(relative: Path) -> str | None:
    for part in relative.parts[:-1]:
        if part.lower() in SPLIT_NAMES:
            return SPLIT_NAMES[part.lower()]
    return None


def _yolo_names(root: Path) -> list[str]:
    for name in ("data.yaml", "dataset.yaml", "data.yml"):
        path = root / name
        if path.is_file():
            return _parse_yaml_names(_source_file(root, path).read_text("utf-8", errors="replace"))
    path = root / "classes.txt"
    if path.is_file():
        return [line.strip() for line in _source_file(root, path).read_text("utf-8").splitlines()
                if line.strip()]
    return []


def _parse_yaml_names(text: str) -> list[str]:
    """Read the ``names`` list or mapping of a YOLO data file without a YAML dependency."""
    inline = re.search(r"^names\s*:\s*\[(.*?)\]", text, re.MULTILINE | re.DOTALL)
    if inline:
        return [item.strip().strip("'\"") for item in inline.group(1).split(",") if item.strip()]
    block = re.search(r"^names\s*:\s*\n((?:[ \t]+.*\n?)+)", text, re.MULTILINE)
    if not block:
        return []
    names: dict[int, str] = {}
    listed: list[str] = []
    for line in block.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        mapped = re.match(r"^(\d+)\s*:\s*(.+)$", line)
        if mapped:
            names[int(mapped.group(1))] = mapped.group(2).strip().strip("'\"")
        elif line.startswith("-"):
            listed.append(line[1:].strip().strip("'\""))
    return [names[key] for key in sorted(names)] if names else listed


def _yolo_label(image: Path, root: Path) -> Path | None:
    relative = image.relative_to(root)
    parts = list(relative.parts)
    for index, part in enumerate(parts[:-1]):
        if part == "images":
            candidate = root.joinpath(*parts[:index], "labels", *parts[index + 1:]).with_suffix(".txt")
            if candidate.is_file():
                return _source_file(root, candidate)
    sibling = image.with_suffix(".txt")
    return _source_file(root, sibling) if sibling.is_file() else None


def _folder_member(path: Path, root: Path, folder: str) -> tuple[tuple[str, ...], str] | None:
    parts = path.relative_to(root).parts
    index = next((number for number, part in enumerate(parts[:-1]) if part.lower() == folder), None)
    if index is None:
        return None
    key = tuple(part.lower() for part in (*parts[:index], *parts[index + 1:-1]))
    return key, path.stem.lower()


def _mask_pairs(root: Path) -> tuple[list[tuple[Path, Path]], list[Path], list[Path]]:
    images: dict[tuple[tuple[str, ...], str], Path] = {}
    masks: dict[tuple[tuple[str, ...], str], Path] = {}
    for path in _images(root):
        if key := _folder_member(path, root, "images"):
            images.setdefault(key, path)
        elif key := _folder_member(path, root, "masks"):
            masks.setdefault(key, path)
    shared = sorted(set(images) & set(masks))
    return ([(images[key], masks[key]) for key in shared],
            [images[key] for key in sorted(set(images) - set(masks))],
            [masks[key] for key in sorted(set(masks) - set(images))])


def _coco_files(root: Path) -> list[Path]:
    result = []
    for path in sorted([*root.glob("*.json"), *(root / "annotations").glob("*.json")]):
        path = _source_file(root, path)
        try:
            document = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(document, dict) and {"images", "annotations", "categories"} <= set(document):
            result.append(path)
    return result


def detect_format(root: Path) -> str:
    from .local_annotations import detect

    if _yolo_names(root):
        return "yolo"
    if annotated := detect(root):
        return annotated
    if any(
        "labels" in {part.lower() for part in path.relative_to(root).parts[:-1]}
        for path in _source_files(root) if path.suffix.lower() == ".txt"
    ):
        return "yolo"
    pairs, unmatched_images, unmatched_masks = _mask_pairs(root)
    if pairs or (unmatched_images and unmatched_masks):
        return "mask_folder"
    if _coco_files(root):
        return "coco"
    children = [item for item in root.iterdir() if item.is_dir()]
    if children:
        return "image_folder"
    raise UserError("无法识别数据集格式", "cv_unknown_format")


def _suggest_group(paths: list[Path]) -> tuple[str, str | None]:
    stems = [path.stem for path in paths]
    if len(stems) >= 2 and all(re.match(r"^DJI_\d{14}_\d{4}_", stem, re.IGNORECASE)
                               for stem in stems):
        return "pattern", r"(?:^|/)(DJI_\d{14}_\d{4})_"
    return "image", None


def inspect_source(root: Path, task_type: TaskType, *, for_annotation: bool = False) -> dict:
    """Inspect a user-selected source without copying it or guessing formats through failed Jobs."""
    from . import local_annotations

    root = _source_root(root)
    detected = "unlabeled" if for_annotation else detect_format(root)
    warnings: list[str] = []
    classes: list[str] = []
    annotation_files = 0
    matched: int | None = None
    unmatched_images = unmatched_annotations = 0
    if detected == "unlabeled":
        paths = _unlabelled_images(root)
        compatible = bool(paths)
    elif detected in local_annotations.FORMATS:
        paths, annotation_files, classes, matched = local_annotations.inspect(root, detected, task_type)
        compatible = bool(classes)
    elif detected == "mask_folder":
        pairs, missing_masks, missing_images = _mask_pairs(root)
        paths = [image for image, _mask in pairs]
        annotation_files = len(pairs)
        matched = len(pairs)
        unmatched_images, unmatched_annotations = len(missing_masks), len(missing_images)
        compatible = task_type in {"object_detection", "instance_segmentation", "semantic_segmentation"}
        if task_type == "semantic_segmentation":
            warnings.append("掩膜将按类别区域生成语义覆盖层")
        else:
            warnings.append("掩膜将按连通区域生成目标；相互粘连的实例不会自动拆分")
        if missing_masks or missing_images:
            warnings.append(f"有 {len(missing_masks)} 张图像缺少掩膜，{len(missing_images)} 个掩膜缺少图像")
    elif detected == "yolo":
        paths = _images(root)
        annotation_files = sum(_yolo_label(image, root) is not None for image in paths)
        classes = _yolo_names(root)
        compatible = task_type in {"object_detection", "instance_segmentation"}
        if annotation_files == 0:
            warnings.append("没有找到与图像配对的 YOLO 标注")
    elif detected == "coco":
        paths = _images(root)
        annotation_files = len(_coco_files(root))
        compatible = task_type in {"object_detection", "instance_segmentation", "semantic_segmentation"}
    else:
        paths = _images(root)
        annotation_files = len(paths)
        compatible = task_type == "image_classification"
    group_by, group_pattern = _suggest_group(paths)
    source_splits = sorted({split for path in paths if (split := _source_split(path.relative_to(root)))})
    groups: dict[str, set[str]] = defaultdict(set)
    for path in paths:
        relative = path.relative_to(root)
        group = _group(relative, group_by, group_pattern)
        if split := _source_split(relative):
            groups[group].add(split)
    leakage = sum(len(splits) > 1 for splits in groups.values())
    if leakage:
        warnings.append(f"原始训练／验证／测试划分有 {leakage} 个分组跨集合")
    if not compatible:
        warnings.append("数据格式与当前任务类型不兼容")
    return {
        "path": str(root.resolve()), "detected_format": detected, "task_type": task_type,
        "compatible": compatible, "image_count": len(paths),
        "annotation_file_count": annotation_files, "matched_pair_count": matched,
        "unmatched_image_count": unmatched_images,
        "unmatched_annotation_count": unmatched_annotations, "source_splits": source_splits,
        "classes": classes, "suggested_group_by": group_by,
        "suggested_group_pattern": group_pattern, "suggested_group_count": len(groups),
        "source_split_leakage_groups": leakage, "warnings": warnings,
    }


def _binary_mask(mask_path: Path) -> np.ndarray:
    """Foreground of a binary mask as 0/255; Otsu separates anti-aliased or JPEG-like edges."""
    from PIL import Image

    try:
        with Image.open(mask_path) as picture:
            mask = np.asarray(picture.convert("L"))
    except Exception as error:
        raise UserError(f"无法读取掩膜：{mask_path.name}", "cv_invalid_mask") from error
    if not np.any(mask):
        return np.zeros_like(mask)
    _threshold, binary = cv2.threshold(mask, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return binary


def store_label_map(workshop: Path, labels: np.ndarray) -> dict:
    """Freeze a per-pixel class map (0 background, k + 1 for class k) as a lossless PNG blob."""
    ok, encoded = cv2.imencode(".png", labels.astype(np.uint8))
    if not ok:
        raise UserError("无法保存语义标签图", "cv_invalid_mask")
    data = encoded.tobytes()
    digest = hashlib.sha256(data).hexdigest()
    relative = f"blobs/sha256/{digest[:2]}/{digest}.png"
    target = workshop / relative
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        try:
            _publish_blob(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return {"blob": relative, "sha256": digest, "encoding": "class_index_png"}


def _mask_objects(mask_path: Path, task_type: str, binary: np.ndarray | None = None) -> list[dict]:
    binary = _binary_mask(mask_path) if binary is None else binary
    if not np.any(binary):
        return []
    contours, _hierarchy = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    objects = []
    for contour in contours:
        if cv2.contourArea(contour) < 4:
            continue
        x, y, width, height = cv2.boundingRect(contour)
        polygon = None
        if task_type in {"instance_segmentation", "semantic_segmentation"}:
            epsilon = max(0.5, 0.005 * cv2.arcLength(contour, True))
            points = cv2.approxPolyDP(contour, epsilon, True).reshape(-1, 2)
            if len(points) < 3:
                points = np.asarray([[x, y], [x + width, y], [x + width, y + height],
                                     [x, y + height]])
            polygon = [[float(px), float(py)] for px, py in points]
        objects.append({"class_id": 0, "bbox": [float(x), float(y), float(width), float(height)],
                        "polygon": polygon})
    return objects


def _group(relative: Path, group_by: str, pattern: str | None) -> str:
    if group_by == "directory":
        parents = [part for part in relative.parts[:-1] if part.lower() not in SPLIT_NAMES
                   and part not in {"images", "labels"}]
        return "/".join(parents) or "."
    if group_by == "pattern":
        if not pattern:
            raise UserError("分组规则缺失", "cv_group_pattern_missing")
        match = re.search(pattern, relative.as_posix())
        if not match:
            raise UserError(f"分组规则未匹配：{relative.as_posix()}", "cv_group_pattern_unmatched")
        return match.group(1) if match.groups() else match.group(0)
    return relative.as_posix()


def _object(class_id: int, bbox: list[float], polygon: list[list[float]] | None, index: int) -> dict:
    return {"id": f"o{index}", "class_id": class_id, "bbox": [round(value, 3) for value in bbox],
            "polygon": polygon, "source": "import", "review": "accepted"}


def import_dataset(
    workshop: Path, source: Path, *, task_type: TaskType, data_format: str = "auto",
    classes: list[str] | None = None, group_by: str = "image", group_pattern: str | None = None,
    progress: Callable[[float, str], None] = lambda *_: None, cancel=None,
    limit: int = 200000,
) -> tuple[dict, dict]:
    """Return (dataset manifest, annotation revision); images are copied into the blob store."""
    from . import local_annotations

    source = _source_root(source)
    data_format = detect_format(source) if data_format == "auto" else data_format
    if data_format in local_annotations.FORMATS:
        return local_annotations.import_local(
            workshop, source, data_format, task_type=task_type, group_by=group_by,
            group_pattern=group_pattern, progress=progress, cancel=cancel)
    if data_format == "image_folder" and task_type != "image_classification":
        raise UserError("图像文件夹格式只用于分类任务", "cv_format_task_mismatch")
    if data_format not in {"image_folder", "unlabeled"} and task_type == "image_classification":
        raise UserError("分类任务请使用按类别分目录的图像", "cv_format_task_mismatch")
    if task_type == "semantic_segmentation" and data_format not in {"mask_folder", "coco", "unlabeled"}:
        raise UserError("语义分割数据请使用图像与掩膜或 COCO 多边形格式", "cv_format_task_mismatch")
    entries: list[tuple[Path, list[dict] | int | None]] = []
    # Semantic masks keep their exact pixels; polygons only serve previews and counts.
    label_sources: dict[Path, Path] = {}
    names = list(classes or [])
    copy_start = 0.05
    if data_format == "unlabeled":
        if not names:
            raise UserError("待标注图像需要先定义类别", "cv_annotation_spec_required", 409)
        entries = [(image, None) for image in _unlabelled_images(source)]
    elif data_format == "yolo":
        names = names or _yolo_names(source)
        for image in _images(source):
            label = _yolo_label(image, source)
            entries.append((image, [] if label is None else _parse_yolo(label, image, task_type)))
        if not names:
            used = {item["class_id"] for _, objects in entries for item in objects or []}
            names = [f"class_{index}" for index in range(max(used, default=-1) + 1)]
    elif data_format == "coco":
        names, entries = _parse_coco(source, task_type)
    elif data_format == "mask_folder":
        if len(names) != 1:
            raise UserError("二值掩膜数据需要且只能指定一个类别", "cv_mask_class_ambiguous")
        pairs, missing_masks, missing_images = _mask_pairs(source)
        if not pairs:
            raise UserError("没有找到 images 与 masks 同名配对", "cv_mask_pairs_missing")
        if missing_masks or missing_images:
            raise UserError(
                f"图像与掩膜未完全配对：{len(missing_masks)} 张图像缺少掩膜，"
                f"{len(missing_images)} 个掩膜缺少图像", "cv_mask_pairs_incomplete")
        entries = []
        for index, (image, mask) in enumerate(pairs, start=1):
            if cancel is not None and cancel.is_set():
                raise UserError("已取消", "cancelled")
            entries.append((image, _mask_objects(mask, task_type)))
            if task_type == "semantic_segmentation":
                label_sources[image] = mask
            if index % 25 == 0 or index == len(pairs):
                progress(0.02 + 0.18 * index / len(pairs), f"解析掩膜 {index}/{len(pairs)}")
        copy_start = 0.22
    elif data_format == "image_folder":
        folder_classes: dict[str, int] = {}
        for image in _images(source):
            relative = image.relative_to(source)
            parents = [part for part in relative.parts[:-1] if part.lower() not in SPLIT_NAMES]
            if not parents:
                continue
            label = parents[-1]
            folder_classes.setdefault(label, len(folder_classes))
            entries.append((image, folder_classes[label]))
        discovered = sorted(folder_classes)
        names = names or discovered
        remap = {label: names.index(label) for label in folder_classes if label in names}
        if len(remap) != len(folder_classes):
            raise UserError("类别目录与类别列表不一致", "cv_class_mismatch")
        reverse = {value: key for key, value in folder_classes.items()}
        entries = [(image, remap[reverse[label]]) for image, label in entries]  # type: ignore[index]
    else:
        raise UserError("数据集格式无效", "cv_unknown_format")
    if not entries:
        raise UserError("数据集中没有图像", "cv_empty_dataset")
    if len(entries) > limit:
        raise UserError(f"图像数量超过 {limit}", "cv_dataset_too_large")
    if task_type != "image_classification" and data_format != "unlabeled":
        if not any(objects for _, objects in entries):
            raise UserError("数据集中没有有效标注，未创建数据集", "cv_no_annotations")
        for _, objects in entries:
            for item in objects or []:
                if not 0 <= item["class_id"] < len(names):
                    raise UserError("标注类别超出类别列表", "cv_class_mismatch")
    images, items = [], []
    for index, (path, annotation) in enumerate(entries, start=1):
        if cancel is not None and cancel.is_set():
            raise UserError("已取消", "cancelled")
        relative = path.relative_to(source)
        blob, digest = store_blob(workshop, path)
        width, height = image_size(workshop / blob)
        image_id = f"i{index:06d}"
        groups = {"group": _group(relative, group_by, group_pattern)}
        if split := _source_split(relative):
            groups["source_split"] = split
        images.append({"id": image_id, "blob": blob, "sha256": digest, "file": relative.as_posix(),
                       "width": width, "height": height, "groups": groups})
        if task_type == "image_classification":
            labels = ([{"id": "label", "class_id": annotation, "source": "import", "review": "accepted"}]
                      if annotation is not None else [])
            items.append({"image_id": image_id, "label": annotation, "objects": labels})
        else:
            objects = [dict(item, id=f"o{number}") for number, item in
                       enumerate(_absolute(annotation or [], width, height), start=1)]
            item = {"image_id": image_id, "objects": objects}
            if path in label_sources:
                binary = _binary_mask(label_sources[path])
                if binary.shape != (height, width):
                    raise UserError(f"掩膜尺寸与图像不一致：{relative.as_posix()}", "cv_mask_size_mismatch")
                item["mask"] = store_label_map(workshop, (binary > 0).astype(np.uint8))
            items.append(item)
        if index % 25 == 0 or index == len(entries):
            progress(copy_start + (0.9 - copy_start) * index / len(entries),
                     f"导入 {index}/{len(entries)}")
    manifest = {"schema": "yzpt.cv.dataset/1", "task_type": task_type, "classes": names,
                "format": data_format, "group_by": group_by, "group_pattern": group_pattern,
                "images": images}
    revision = {"schema": "yzpt.cv.annotations/1", "task_type": task_type, "classes": names,
                "revision": 1, "source": "import", "items": items}
    return manifest, revision


def _parse_yolo(label: Path, image: Path, task_type: str) -> list[dict]:
    objects = []
    for number, line in enumerate(label.read_text("utf-8", errors="replace").splitlines(), start=1):
        values = line.split()
        if not values:
            continue
        try:
            class_id, numbers = int(float(values[0])), [float(value) for value in values[1:]]
        except ValueError as error:
            raise UserError(f"标注格式无效：{label.name} 第 {number} 行", "cv_invalid_label") from error
        if len(numbers) == 4:
            cx, cy, w, h = numbers
            objects.append({"class_id": class_id, "normalized_box": [cx - w / 2, cy - h / 2, w, h],
                            "normalized_polygon": None})
        elif len(numbers) >= 6 and len(numbers) % 2 == 0:
            points = [[numbers[i], numbers[i + 1]] for i in range(0, len(numbers), 2)]
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            objects.append({"class_id": class_id,
                            "normalized_box": [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)],
                            "normalized_polygon": points})
        else:
            raise UserError(f"标注格式无效：{label.name} 第 {number} 行", "cv_invalid_label")
    if task_type in {"instance_segmentation", "semantic_segmentation"} and any(
            item["normalized_polygon"] is None for item in objects):
        raise UserError(f"实例分割标注缺少多边形：{label.name}", "cv_invalid_label")
    return objects


def _absolute(objects: list[dict], width: int, height: int) -> list[dict]:
    result = []
    for index, item in enumerate(objects, start=1):
        if "normalized_box" in item:
            x, y, w, h = item["normalized_box"]
            bbox = [x * width, y * height, w * width, h * height]
            polygon = ([[round(px * width, 2), round(py * height, 2)] for px, py in item["normalized_polygon"]]
                       if item.get("normalized_polygon") else None)
        else:
            bbox, polygon = item["bbox"], item.get("polygon")
        result.append(_object(item["class_id"], bbox, polygon, index))
    return result


def _parse_coco(root: Path, task_type: str) -> tuple[list[str], list[tuple[Path, list[dict]]]]:
    files = [_source_file(root, path)
             for path in sorted([*root.glob("*.json"), *(root / "annotations").glob("*.json")])]
    categories: dict[int, str] = {}
    entries: list[tuple[Path, list[dict]]] = []
    seen: set[Path] = set()
    for path in files:
        try:
            document = json.loads(path.read_text("utf-8"))
        except ValueError as error:
            raise UserError(f"COCO 文件无效：{path.name}", "cv_invalid_label") from error
        if not {"images", "annotations", "categories"} <= set(document):
            continue
        for category in document["categories"]:
            categories.setdefault(int(category["id"]), str(category["name"]))
        by_image = defaultdict(list)
        for annotation in document["annotations"]:
            by_image[annotation["image_id"]].append(annotation)
        for image in document["images"]:
            file_name = Path(str(image["file_name"]))
            if file_name.is_absolute() or ".." in file_name.parts:
                raise UserError("COCO 图像路径超出授权目录", "cv_source_outside_root", 403)
            candidates = [path.parent / file_name, root / file_name,
                          root / "images" / file_name,
                          path.parent / path.stem / file_name]
            location = next((item for item in candidates if item.is_file()), None)
            if location is None:
                raise UserError(f"COCO 图像缺失：{image['file_name']}", "cv_image_missing")
            location = _source_file(root, location)
            if location in seen:
                continue
            seen.add(location)
            objects = []
            for annotation in by_image.get(image["id"], []):
                if annotation.get("iscrowd"):
                    continue
                segmentation = annotation.get("segmentation")
                polygon = None
                if isinstance(segmentation, list) and segmentation and isinstance(segmentation[0], list):
                    largest = max(segmentation, key=len)
                    polygon = [[float(largest[i]), float(largest[i + 1])] for i in range(0, len(largest) - 1, 2)]
                if task_type in {"instance_segmentation", "semantic_segmentation"} and polygon is None:
                    continue
                objects.append({"category_id": int(annotation["category_id"]),
                                "bbox": [float(value) for value in annotation["bbox"]],
                                "polygon": polygon})
            entries.append((location, objects))
    if not categories:
        raise UserError("未找到 COCO 标注", "cv_unknown_format")
    ordered = sorted(categories)
    index = {category: position for position, category in enumerate(ordered)}
    names = [categories[category] for category in ordered]
    normalized = []
    for location, objects in entries:
        normalized.append((location, [{"class_id": index[item["category_id"]], "bbox": item["bbox"],
                                        "polygon": item["polygon"]} for item in objects]))
    return names, normalized


def has_effective_objects(revision: dict) -> bool:
    return any(obj.get("review") != "rejected" for item in revision["items"]
               for obj in item.get("objects", []))


def snapshot_document(dataset_manifest: dict, revision: dict, references: dict, *, summary: bool = False) -> dict:
    items = {item["image_id"]: item for item in revision["items"]}
    images = []
    for image in dataset_manifest["images"]:
        item = items.get(image["id"], {})
        entry = dict(image)
        if dataset_manifest["task_type"] == "image_classification":
            if item.get("label") is None:
                continue  # Unlabelled images cannot enter a training snapshot.
            entry["label"] = item["label"]
        else:
            entry["objects"] = [obj for obj in item.get("objects", []) if obj.get("review") != "rejected"]
            staged = dataset_manifest.get("format") == "unlabeled" or (
                dataset_manifest.get("format") in {"plot_crop", "orthomosaic_tiles"} and item.get("labelled") is False
            )
            if not entry["objects"] and staged and not item.get("reviewed_empty"):
                continue
            if item.get("mask"):
                entry["mask"] = item["mask"]
        images.append(entry)
    if not images and not summary:
        raise UserError("快照中没有已标注图像", "cv_empty_snapshot")
    result = {"schema": "yzpt.cv.snapshot/1", "task_type": dataset_manifest["task_type"],
              "classes": revision["classes"], "references": references, "images": images}
    if "source" in dataset_manifest:
        result["source"] = dataset_manifest["source"]
    return result


def summarize(snapshot: dict) -> dict:
    if snapshot["task_type"] == "image_classification":
        counts = Counter(image["label"] for image in snapshot["images"])
        objects = len(snapshot["images"])
    else:
        counts = Counter(obj["class_id"] for image in snapshot["images"] for obj in image["objects"])
        objects = sum(counts.values())
    return {"image_count": len(snapshot["images"]), "object_count": objects,
            "class_counts": {snapshot["classes"][key]: value for key, value in sorted(counts.items())},
            "group_count": len({image["groups"]["group"] for image in snapshot["images"]})}


def split_document(
    snapshot: dict, *, strategy: Literal["grouped", "source"] = "grouped",
    ratios: tuple[float, float, float] = (0.7, 0.15, 0.15), seed: int = 0, group_key: str = "group",
) -> dict:
    """Assign whole groups to train/val/test so related tiles never leak into the test set."""
    groups: dict[str, list[str]] = defaultdict(list)
    for image in snapshot["images"]:
        key = image["groups"].get(group_key)
        if key is None:
            raise UserError(f"图像缺少分组键：{group_key}", "cv_group_missing")
        groups[str(key)].append(image["id"])
    assignment: dict[str, str] = {}
    if strategy == "source":
        for image in snapshot["images"]:
            split = image["groups"].get("source_split")
            if split not in {"train", "val", "test"}:
                raise UserError("部分图像没有原始划分", "cv_source_split_missing")
            assignment[image["id"]] = split
        leaking = [key for key, members in groups.items()
                   if len({assignment[member] for member in members}) > 1]
        if leaking:
            raise UserError(f"原始划分存在跨集合分组：{len(leaking)} 组", "cv_split_leakage")
    else:
        if len(ratios) != 3 or any(value < 0 for value in ratios) or sum(ratios) <= 0:
            raise UserError("划分比例无效", "cv_invalid_ratios")
        total_ratio = sum(ratios)
        ratios = tuple(value / total_ratio for value in ratios)  # type: ignore[assignment]
        if len(groups) < 3:
            raise UserError("分组数少于 3，无法形成独立测试集", "cv_too_few_groups")
        order = sorted(groups)
        random.Random(seed).shuffle(order)
        total = sum(len(groups[key]) for key in order)
        targets = {"test": ratios[2] * total, "val": ratios[1] * total}
        filled = {"test": 0, "val": 0}
        for key in order:
            size = len(groups[key])
            target = next((name for name in ("test", "val")
                           if targets[name] > 0 and filled[name] + size / 2 <= targets[name]), "train")
            if target != "train":
                filled[target] += size
            for member in groups[key]:
                assignment[member] = target
        for name in ("test", "val"):
            if ratios[("train", "val", "test").index(name)] > 0 and filled[name] == 0:
                # Smallest remaining training group guarantees non-empty requested subsets.
                candidates = sorted((key for key in order if assignment[groups[key][0]] == "train"),
                                    key=lambda key: len(groups[key]))
                if len(candidates) < 2:
                    raise UserError("分组不足以形成验证集与测试集", "cv_too_few_groups")
                for member in groups[candidates[0]]:
                    assignment[member] = name
    counts = Counter(assignment.values())
    if not counts.get("train"):
        raise UserError("训练集为空", "cv_empty_train")
    group_counts = {name: len({key for key, members in groups.items() if assignment[members[0]] == name})
                    for name in ("train", "val", "test")}
    return {"schema": "yzpt.cv.split/1", "strategy": strategy, "group_key": group_key, "seed": seed,
            "ratios": list(ratios), "assignment": dict(sorted(assignment.items())),
            "counts": {name: counts.get(name, 0) for name in ("train", "val", "test")},
            "group_counts": group_counts}


def split_from_assignment(snapshot: dict, assignment: dict[str, str], *, strategy: str,
                          ratios: list[float], seed: int, group_key: str = "group") -> dict:
    """A recorded assignment (e.g. a bundled example) in the same form as `split_document`."""
    images = {image["id"]: image for image in snapshot["images"]}
    if set(assignment) != set(images) or not set(assignment.values()) <= {"train", "val", "test"}:
        raise UserError("划分与快照图像不一致", "cv_split_mismatch")
    groups: dict[str, set] = defaultdict(set)
    for identifier, subset in assignment.items():
        groups[str(images[identifier]["groups"].get(group_key))].add(subset)
    if any(len(subsets) > 1 for subsets in groups.values()):
        raise UserError("划分存在跨集合分组", "cv_split_leakage")
    counts = Counter(assignment.values())
    group_counts = Counter(next(iter(subsets)) for subsets in groups.values())
    return {"schema": "yzpt.cv.split/1", "strategy": strategy, "group_key": group_key, "seed": seed,
            "ratios": list(ratios), "assignment": dict(sorted(assignment.items())),
            "counts": {name: counts.get(name, 0) for name in ("train", "val", "test")},
            "group_counts": {name: group_counts.get(name, 0) for name in ("train", "val", "test")}}


def _link(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return
    try:
        os.link(source, target)  # Internal read-only training copy; blobs are immutable.
    except OSError:
        shutil.copyfile(source, target)


def export_yolo(workshop: Path, snapshot: dict, split: dict, target: Path,
                subsets: tuple[str, ...]) -> Path:
    """Write an Ultralytics dataset for the requested subsets; returns data.yaml (or the root)."""
    task = YOLO_TASK[snapshot["task_type"]]
    names = snapshot["classes"]
    assignment = split["assignment"]
    for image in snapshot["images"]:
        subset = assignment.get(image["id"])
        if subset not in subsets:
            continue
        blob = workshop / image["blob"]
        suffix = blob.suffix
        if task == "classify":
            _link(blob, target / subset / _class_folder(image["label"], names) / f"{image['id']}{suffix}")
            continue
        _link(blob, target / "images" / subset / f"{image['id']}{suffix}")
        lines = []
        width, height = image["width"], image["height"]
        for obj in image["objects"]:
            if task == "segment":
                if not obj.get("polygon"):
                    continue
                coords = " ".join(f"{min(max(x / width, 0), 1):.6f} {min(max(y / height, 0), 1):.6f}"
                                  for x, y in obj["polygon"])
                lines.append(f"{obj['class_id']} {coords}")
            else:
                x, y, w, h = obj["bbox"]
                cx, cy = (x + w / 2) / width, (y + h / 2) / height
                lines.append(f"{obj['class_id']} {cx:.6f} {cy:.6f} {w / width:.6f} {h / height:.6f}")
        label = target / "labels" / subset / f"{image['id']}.txt"
        label.parent.mkdir(parents=True, exist_ok=True)
        label.write_text("\n".join(lines) + ("\n" if lines else ""), "utf-8")
    if task == "classify":
        for subset in subsets:
            for index in range(len(names)):
                (target / subset / _class_folder(index, names)).mkdir(parents=True, exist_ok=True)
        return target
    lines = [f"path: {json.dumps(target.as_posix())}"]
    for subset in ("train", "val", "test"):
        if subset in subsets:
            lines.append(f"{subset}: images/{subset}")
    if "val" not in subsets and "test" in subsets:
        lines.append("val: images/test")
    if "train" not in subsets:
        lines.append(f"train: images/{subsets[0]}")
    lines.append("names:")
    lines.extend(f"  {index}: {json.dumps(name, ensure_ascii=False)}" for index, name in enumerate(names))
    data = target / "data.yaml"
    data.write_text("\n".join(lines) + "\n", "utf-8")
    return data


def semantic_label_map(workshop: Path, image: dict) -> np.ndarray:
    """Per-pixel classes (0 background, k + 1 for class k) of one snapshot image.

    Masks imported from paired label images are exact. Polygon annotations (COCO, or snapshots
    frozen before label maps existed) are rasterized with their recorded classes.
    """
    width, height = image["width"], image["height"]
    if image.get("mask"):
        blob = workshop / image["mask"]["blob"]
        if file_digest(blob) != image["mask"]["sha256"]:
            raise UserError("语义标签图校验值不匹配", "cv_manifest_hash_mismatch", 409)
        labels = cv2.imdecode(np.fromfile(blob, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if labels is None or labels.shape[:2] != (height, width):
            raise UserError("语义标签图无法读取或尺寸不一致", "cv_invalid_mask")
        return labels if labels.ndim == 2 else labels[..., 0]
    labels = np.zeros((height, width), dtype=np.uint8)
    for obj in image.get("objects", []):
        if obj.get("polygon") and obj.get("review") != "rejected":
            points = np.round(np.asarray(obj["polygon"], dtype=np.float64)).astype(np.int32)
            cv2.fillPoly(labels, [points], int(obj["class_id"]) + 1)
    return labels


def export_semantic(workshop: Path, snapshot: dict, split: dict, target: Path,
                    subsets: tuple[str, ...]) -> Path:
    """Write images and class-index PNG label maps; returns the dataset.json the runner reads."""
    names = snapshot["classes"]
    if len(names) > 254:
        raise UserError("语义分割类别过多", "cv_class_mismatch")
    listing: dict[str, list[dict]] = {subset: [] for subset in subsets}
    for image in snapshot["images"]:
        subset = split["assignment"].get(image["id"])
        if subset not in subsets:
            continue
        blob = workshop / image["blob"]
        picture = target / "images" / subset / f"{image['id']}{blob.suffix}"
        _link(blob, picture)
        label = target / "masks" / subset / f"{image['id']}.png"
        label.parent.mkdir(parents=True, exist_ok=True)
        if image.get("mask"):
            semantic_label_map(workshop, image)  # Verifies the frozen blob before linking it.
            _link(workshop / image["mask"]["blob"], label)
        else:
            ok, encoded = cv2.imencode(".png", semantic_label_map(workshop, image))
            if not ok:
                raise UserError("无法写入语义标签图", "cv_invalid_mask")
            label.write_bytes(encoded.tobytes())
        listing[subset].append({"image_id": image["id"], "image": str(picture), "mask": str(label),
                                "group": str(image["groups"].get(split.get("group_key", "group")))})
    document = {"schema": "yzpt.cv.semantic-export/1", "classes": names,
                "labels": ["background", *names], "subsets": listing}
    path = target / "dataset.json"
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), "utf-8")
    return path


def _class_folder(index: int, names: list[str]) -> str:
    """Ultralytics orders classification classes alphabetically; the prefix keeps our order."""
    return f"{index:03d}_{_safe(names[index])}"


def _safe(name: str) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|]+", "_", name).strip() or "class"
    return cleaned


def gt_counts(snapshot: dict, split: dict, subset: str) -> dict[str, int]:
    return {image["id"]: len(image.get("objects", [])) for image in snapshot["images"]
            if split["assignment"].get(image["id"]) == subset}
