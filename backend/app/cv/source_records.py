"""Publish derived images through the workshop's existing manifest and revision contracts."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..core import UserError
from . import dataset


def check_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise UserError("已取消", "cancelled")


@dataclass
class Sample:
    path: Path
    file: str
    groups: dict
    objects: list[dict] = field(default_factory=list)
    label: int | None = None
    mask: np.ndarray | None = None
    metadata: dict = field(default_factory=dict)
    labelled: bool = False


def collect(
    root: Path, samples: Iterable[Sample], *, task_type: str, names: list[str],
    data_format: str, provenance: dict, cancel, source: str,
) -> tuple[dict, dict]:
    images, items = [], []
    for index, sample in enumerate(samples, start=1):
        check_cancel(cancel)
        if index > 200000:
            raise UserError("图像数量超过 200000", "cv_dataset_too_large")
        blob, digest = dataset.store_blob(root, sample.path)
        width, height = dataset.image_size(root / blob)
        identifier = f"i{index:06d}"
        images.append({
            "id": identifier, "blob": blob, "sha256": digest, "file": sample.file,
            "width": width, "height": height, "groups": sample.groups, **sample.metadata,
        })
        item = {"image_id": identifier, "labelled": sample.labelled}
        if task_type == "image_classification":
            item.update(label=sample.label, source=source,
                        review="accepted" if sample.label is not None else "unreviewed")
        else:
            item["objects"] = sample.objects
            if sample.mask is not None:
                if sample.mask.shape != (height, width):
                    raise UserError(f"掩膜尺寸与图像不一致：{sample.file}", "cv_mask_size_mismatch")
                item["mask"] = dataset.store_label_map(root, sample.mask)
        items.append(item)
    if not images:
        raise UserError("数据集中没有可读取的图像", "cv_empty_dataset")
    return (
        {"schema": "yzpt.cv.dataset/1", "task_type": task_type, "classes": names,
         "format": data_format, "group_by": "source", "images": images, "source": provenance},
        {"schema": "yzpt.cv.annotations/1", "task_type": task_type, "classes": names,
         "revision": 1, "source": source, "items": items},
    )
