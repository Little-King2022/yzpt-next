"""Import self-contained Parquet shards listed by a pinned Hugging Face dataset card."""

from __future__ import annotations

import fnmatch
import json
import math
import re
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import yaml
from PIL import Image

from ..core import Settings, UserError
from . import dataset, hub, runtime
from .schemas import HubDatasetSource
from .source_records import Sample, check_cancel, collect


def _unsupported(message: str) -> UserError:
    return UserError(message, "hub_dataset_schema_unsupported", 422)


def _features(value) -> dict:
    if isinstance(value, list):
        return {item["name"]: item.get("dtype", item) for item in value
                if isinstance(item, dict) and "name" in item}
    if isinstance(value, dict):
        return {key: item for key, item in value.items() if key != "_type"}
    return {}


def _is_image(feature) -> bool:
    return feature == "image" or (isinstance(feature, dict) and feature.get("_type") == "Image")


def _names(feature) -> list[str]:
    if not isinstance(feature, dict):
        return []
    value = feature.get("class_label", feature).get("names")
    if isinstance(value, dict):
        ordered = sorted((int(key), name) for key, name in value.items())
        if [key for key, _ in ordered] != list(range(len(ordered))):
            return []
        value = [name for _, name in ordered]
    return value if isinstance(value, list) and all(isinstance(name, str) and name for name in value) else []


def _object_features(feature) -> dict:
    if isinstance(feature, dict):
        feature = feature.get("sequence", feature.get("list", feature.get("feature", feature)))
    if isinstance(feature, list) and len(feature) == 1 and "name" not in feature[0]:
        feature = feature[0]
    return _features(feature)


def _card(settings: Settings, info, cancel) -> dict:
    readme = next((item for item in info.siblings or [] if item.rfilename == "README.md"), None)
    if readme is None or (readme.size or 0) > 2_000_000:
        raise _unsupported("数据集缺少可读取的 README 卡片")
    file = hub.download_dataset_file(settings, info, readme, cancel)
    try:
        text = Path(file.path).read_text("utf-8-sig")
        match = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.S)
        card = yaml.safe_load(match.group(1)) if match else None
    except (UnicodeError, yaml.YAMLError) as error:
        raise _unsupported("无法读取 Hugging Face 数据集卡片") from error
    if not isinstance(card, dict):
        raise _unsupported("数据集卡片缺少结构化特征")
    return card | {"card_sha256": file.sha256}


def _shards(info, config: dict, config_name: str, multiple: bool, split_names: list[str]) -> list[tuple]:
    members = sorted((entry for entry in info.siblings or [] if entry.rfilename.endswith(".parquet")),
                     key=lambda entry: entry.rfilename)
    paths = config.get("data_files") or []
    paths = [paths] if isinstance(paths, dict) else paths
    shards = {}
    for item in paths:
        patterns = item.get("path", [])
        for pattern in [patterns] if isinstance(patterns, str) else patterns:
            for entry in members:
                if fnmatch.fnmatchcase(entry.rfilename, pattern):
                    split = str(item["split"])
                    if entry.rfilename in shards and shards[entry.rfilename][1] != split:
                        raise _unsupported("同一 Parquet 分片被卡片分配给多个划分")
                    shards[entry.rfilename] = (entry, split)
    if not paths:
        for entry in members:
            if multiple and not entry.rfilename.startswith(f"{config_name}/"):
                continue
            match = re.match(r"^(.+?)(?:-\d+-of-\d+)?\.parquet$", Path(entry.rfilename).name)
            split = match.group(1) if match else ""
            if split not in split_names:
                split = next((part for part in Path(entry.rfilename).parts[:-1] if part in split_names), "")
            if split:
                shards[entry.rfilename] = (entry, split)
    if not shards or set(split_names) - {split for _, split in shards.values()}:
        raise _unsupported("当前提交缺少卡片所列划分的 Parquet 文件")
    order = {name: index for index, name in enumerate(split_names)}
    return sorted(shards.values(), key=lambda pair: (order.get(pair[1], len(order)), pair[0].rfilename))


def _inspect(settings: Settings, request: HubDatasetSource, task_type: str, cancel=None) -> dict:
    info = hub.dataset_info(settings, request.repo_id, request.revision)
    card = _card(settings, info, cancel)
    metadata = card.get("dataset_info") or []
    metadata = [metadata] if isinstance(metadata, dict) else metadata
    options = {item.get("config_name") or "default": item for item in metadata}
    selected = request.config or (next(iter(options)) if len(options) == 1 else None)
    if not options:
        raise _unsupported("卡片没有 dataset_info.features")
    if selected not in options:
        raise _unsupported(f"请选择数据集配置：{'、'.join(sorted(options))}")
    config = next((item for item in card.get("configs", []) if item.get("config_name") == selected), {})
    features = _features(options[selected].get("features"))
    if not _is_image(features.get("image")):
        raise _unsupported("数据集需包含 Image 类型的 image 列")
    annotation = "label"
    category = None
    names: list[str] = []
    if task_type == "image_classification":
        names = _names(features.get("label"))
        if not names:
            raise _unsupported("分类数据集需包含有类别名的 ClassLabel 类型 label 列")
    elif task_type == "object_detection":
        annotation = "objects"
        fields = _object_features(features.get(annotation))
        category = next((field for field in ("category", "category_id") if field in fields), None)
        class_feature = fields.get(category)
        if isinstance(class_feature, dict) and "sequence" in class_feature:
            class_feature = class_feature["sequence"]
        names = _names(class_feature)
        if not names or "bbox" not in fields:
            raise _unsupported("检测数据集需包含 COCO xywh 框和有类别名的 objects.category")
    elif task_type in {"semantic_segmentation", "instance_segmentation"}:
        annotation = next((key for key in ("mask", "label") if _is_image(features.get(key))), "")
        if not annotation:
            raise _unsupported("分割数据集需包含 Image 类型的 mask 列")
    else:
        raise _unsupported("不支持此数据集任务")
    if len(names) != len(set(names)):
        raise _unsupported("Hugging Face 数据集类别名称重复")
    split_rows = options[selected].get("splits", [])
    splits = [row["name"] for row in split_rows]
    shards = _shards(info, config, selected, len(options) > 1, splits)
    count = sum(row["num_examples"] for row in split_rows) if split_rows else None
    if count is not None and request.limit is not None:
        count = min(request.limit, count)
    inspection = {
        "path": info.id, "task_type": task_type, "detected_format": "huggingface",
        "compatible": count is None or count > 0, "image_count": count,
        "annotation_file_count": len(shards), "classes": names,
        "source_splits": sorted({dataset.SPLIT_NAMES[split] for _, split in shards if split in dataset.SPLIT_NAMES}),
        "pinned_revision": info.sha,
        "warnings": (["样本上限按数据集划分与分片顺序截取"] if request.limit else [])
        + (["掩膜须为单通道类别索引图，0 为背景，语义分割保留逐像素标签"]
           if task_type in {"semantic_segmentation", "instance_segmentation"} else []),
    }
    return {"inspection": inspection, "info": info, "shards": shards, "config": selected,
            "annotation": annotation, "category": category, "card_sha256": card["card_sha256"]}


def inspect(settings: Settings, request: HubDatasetSource, task_type: str) -> dict:
    try:
        return _inspect(settings, request, task_type)["inspection"]
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise _unsupported("数据集卡片的特征或分片描述无效") from error


def _boxes(value, category: str, width: int, height: int, names: list[str]) -> list[dict]:
    if isinstance(value, dict):
        value = [{category: label, "bbox": box} for label, box in zip(value[category], value["bbox"], strict=True)]
    result = []
    for obj in value:
        label = obj[category]
        x, y, w, h = map(float, obj["bbox"])
        if not 0 <= label < len(names) or not all(math.isfinite(v) for v in (x, y, w, h)):
            raise ValueError("Invalid detection label")
        left, top = max(0, x), max(0, y)
        right, bottom = min(width, x + w), min(height, y + h)
        if right <= left or bottom <= top:
            raise ValueError("Invalid detection box")
        result.append(dataset._object(label, [left, top, right - left, bottom - top], None, len(result) + 1))
    return result


def _sample(directory: Path, row: dict, split: str, task: str, names: list[str], category: str | None) -> Sample:
    path = directory / row["image"]
    width, height = dataset.image_size(path)
    groups = {"group": dataset.file_digest(path)}
    if normalized := dataset.SPLIT_NAMES.get(split):
        groups["source_split"] = normalized
    sample = Sample(path, f"{split}/{path.name}", groups, labelled=True)
    if task == "image_classification":
        label = row["annotation"]
        if not isinstance(label, int) or not 0 <= label < len(names):
            raise ValueError("Invalid classification label")
        sample.label = label
    elif task == "object_detection":
        sample.objects = _boxes(row["annotation"], category, width, height, names)
    else:
        with Image.open(directory / row["annotation"]) as image:
            mask = np.asarray(image)
        if mask.shape != (height, width) or mask.dtype.kind not in "iub":
            raise _unsupported("分割掩膜须为与图像同尺寸的单通道整数索引图")
        used = set(np.unique(mask).tolist())
        if len(names) == 1 and used <= {0, 255}:
            mask = (mask > 0).astype(np.uint8)
            used = {int(value > 0) for value in used}
        if not used <= set(range(len(names) + 1)):
            raise _unsupported("掩膜的像素值超出类别范围；0 为背景，类别从 1 连续编号")
        for value in sorted(used - {0}):
            binary = (mask == value).astype(np.uint8) * 255
            for obj in dataset._mask_objects(path, task, binary):
                sample.objects.append(dataset._object(value - 1, obj["bbox"], obj["polygon"], len(sample.objects) + 1))
        if task == "semantic_segmentation":
            sample.mask = mask.astype(np.uint8)
    return sample


def _samples(settings: Settings, prepared: dict, names: list[str], task: str, working: Path,
             limit: int | None, provenance: dict, progress, cancel) -> Iterator[Sample]:
    remaining = limit if limit is not None else 200001
    shards = prepared["shards"]
    for index, (entry, split) in enumerate(shards):
        check_cancel(cancel)
        start = 0.05 + 0.83 * index / len(shards)
        progress(start, f"下载数据分片 {index + 1}/{len(shards)}")
        file = hub.download_dataset_file(settings, prepared["info"], entry, cancel)
        with TemporaryDirectory(dir=working, prefix="shard-") as temp:
            directory = Path(temp)
            runtime.run_operation(
                "hf_parquet", {"path": file.path, "directory": str(directory), "limit": remaining,
                               "annotation": prepared["annotation"], "mask": task.endswith("segmentation")},
                directory, cancel=cancel,
                on_message=lambda msg: progress(
                    start + 0.4 * (0.83 / len(shards)), msg["message"]) if msg["type"] == "progress" else None,
            )
            rows = 0
            with (directory / "rows.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    check_cancel(cancel)
                    try:
                        sample = _sample(directory, json.loads(line), split, task, names, prepared["category"])
                    except (KeyError, OSError, TypeError, ValueError) as error:
                        raise _unsupported("Parquet 中的图像或标签与数据集卡片不一致") from error
                    sample.file = f"{entry.rfilename}#{rows}"
                    yield sample
                    rows += 1
            provenance["files"].append({"file": file.filename, "sha256": file.sha256, "rows": rows, "split": split})
        remaining -= rows
        if not remaining:
            break


def import_hub(settings: Settings, workshop: Path, request: HubDatasetSource, *, task_type: str,
               classes: list[str] | None, working: Path, progress, cancel) -> tuple[dict, dict]:
    try:
        prepared = _inspect(settings, request, task_type, cancel)
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise _unsupported("数据集卡片的特征或分片描述无效") from error
    info = prepared["info"]
    names = prepared["inspection"]["classes"]
    if task_type.endswith("segmentation"):
        if not classes or len(set(classes)) != len(classes) or len(classes) > 255:
            raise UserError("请按掩膜索引顺序配置前景类别", "cv_mask_class_ambiguous")
        names = classes
    provenance = {"kind": "huggingface", "repo_id": info.id, "revision": info.sha,
                  "config": prepared["config"], "card_sha256": prepared["card_sha256"], "files": []}
    samples = _samples(settings, prepared, names, task_type, working, request.limit, provenance, progress, cancel)
    manifest, revision = collect(workshop, samples, task_type=task_type, names=names,
                                 data_format="huggingface", provenance=provenance, cancel=cancel, source="import")
    if task_type != "image_classification" and not dataset.has_effective_objects(revision):
        raise UserError("数据集中没有有效标注，未创建数据集", "cv_no_annotations")
    return manifest, revision
