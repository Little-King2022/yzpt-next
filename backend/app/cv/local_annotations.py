"""Read VOC, LabelMe, CVAT for images and Label Studio exports within a granted directory."""

from __future__ import annotations

import base64
import binascii
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, unquote, urlsplit

import cv2
import numpy as np
from PIL import Image

from ..core import UserError
from . import dataset
from .source_records import Sample, check_cancel, collect

FORMATS = {"voc", "labelme", "cvat", "label_studio"}
SEGMENTATION = {"instance_segmentation", "semantic_segmentation"}


@dataclass
class ImageLabels:
    path: Path
    labels: list[dict] = field(default_factory=list)
    choice: str | None = None
    embedded: str | None = None


def _document(path: Path) -> tuple[str | None, dict | list | ET.Element | None]:
    try:
        if path.suffix.lower() == ".xml":
            raw = path.read_bytes()
            if b"<!DOCTYPE" in raw.upper().replace(b"\x00", b""):
                raise UserError(f"标注 XML 不能包含 DTD：{path.name}", "cv_invalid_label")
            document = ET.fromstring(raw)
            if document.tag == "annotation" and document.find("filename") is not None:
                return "voc", document
            if document.tag == "annotations" and document.find("image") is not None:
                return "cvat", document
        else:
            document = json.loads(path.read_text("utf-8-sig"))
            if isinstance(document, dict) and {"imagePath", "shapes"} <= document.keys():
                return "labelme", document
            if isinstance(document, list) and any(isinstance(row, dict)
                    and {"data", "annotations"} <= row.keys() for row in document):
                return "label_studio", document
    except (ET.ParseError, ValueError, OSError):
        pass
    return None, None


def _documents(root: Path):
    for path in sorted(dataset._source_files(root)):
        if path.suffix.lower() in {".xml", ".json"}:
            kind, document = _document(path)
            if kind:
                yield kind, path, document


def detect(root: Path) -> str | None:
    kinds = {kind for kind, _path, _document in _documents(root)}
    if len(kinds) > 1:
        raise UserError("目录包含多种标注格式，请每次选择一种格式的目录", "cv_format_ambiguous")
    return next(iter(kinds), None)


def _image(root: Path, annotation: Path, reference: str, images: list[Path]) -> Path:
    relative = Path(reference.replace("\\", "/"))
    if relative.is_absolute() or PureWindowsPath(reference).anchor:
        raise UserError("标注图像路径超出授权目录", "cv_source_outside_root", 403)
    # LabelMe commonly uses ../images relative to the JSON; validate the resulting lexical path.
    if ".." in relative.parts:
        location = Path(os.path.abspath(annotation.parent / relative))
        if not location.is_relative_to(root) or location.is_file():
            return dataset._source_file(root, location)
        raise UserError(f"缺少标注图像：{reference}", "cv_image_missing")
    for location in (annotation.parent / relative, root / relative, root / "images" / relative,
                     root / "JPEGImages" / relative):
        if location.is_file():
            return dataset._source_file(root, location)
    matches = [path for path in images if path.name == relative.name]
    if len(matches) == 1:
        return matches[0]
    raise UserError(f"无法唯一匹配标注图像：{reference}", "cv_image_missing")


def _name(value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing class")
    return value.strip()


def _label(name: str, points: list | None = None, corners: list | None = None) -> dict:
    return {"name": _name(name), "points": points, "corners": corners}


def _voc(doc: ET.Element) -> list[dict]:
    labels = []
    for item in doc.findall("object"):
        bbox = item.find("bndbox")
        if bbox is None:
            raise ValueError("Missing VOC box")
        x1, y1, x2, y2 = (float(bbox.findtext(name, "")) for name in ("xmin", "ymin", "xmax", "ymax"))
        labels.append(_label(item.findtext("name"), corners=[x1 - 1, y1 - 1, x2, y2]))
    return labels


def _labelme(doc: dict) -> list[dict]:
    labels = []
    for item in doc["shapes"]:
        points = item["points"]
        if item.get("shape_type") == "rectangle" and len(points) == 2:
            (a, b), (c, d) = points
            labels.append(_label(item["label"], corners=[min(a, c), min(b, d), max(a, c), max(b, d)]))
        elif item.get("shape_type", "polygon") == "polygon" and len(points) >= 3:
            labels.append(_label(item["label"], points=points))
    return labels


def _labelme_image(root: Path, path: Path, doc: dict, images: list[Path]) -> ImageLabels:
    labels = _labelme(doc)
    try:
        return ImageLabels(_image(root, path, doc["imagePath"], images), labels)
    except UserError as error:
        embedded = doc.get("imageData")
        if error.code != "cv_image_missing" or not isinstance(embedded, str) or not embedded:
            raise
    try:
        with Image.open(BytesIO(base64.b64decode(embedded, validate=True))) as image:
            image.verify()
    except (OSError, binascii.Error) as error:
        raise UserError(f"LabelMe 内嵌图像无效：{path.name}", "cv_invalid_image") from error
    return ImageLabels(path.with_suffix(".png"), labels, embedded=embedded)


def _cvat(image: ET.Element) -> list[dict]:
    labels = []
    for item in image:
        if item.tag == "box" and not float(item.get("rotation", 0)):
            labels.append(_label(item.attrib["label"], corners=[
                float(item.attrib[key]) for key in ("xtl", "ytl", "xbr", "ybr")]))
        elif item.tag == "polygon":
            points = [[float(value) for value in point.split(",")] for point in item.attrib["points"].split(";")]
            labels.append(_label(item.attrib["label"], points=points))
    return labels


def _ls_reference(reference: str) -> str:
    url = urlsplit(reference)
    if url.scheme or url.netloc:
        raise UserError("Label Studio 导出引用远程图像，请准备本地图像", "cv_image_missing")
    if url.path == "/data/local-files/":
        return parse_qs(url.query).get("d", [""])[0]
    if url.path.startswith("/data/upload/"):
        # Label Studio prefixes uploaded filenames with a random hexadecimal identifier.
        return re.sub(r"^[0-9a-f]{8}-", "", unquote(url.path.rsplit("/", 1)[-1]), flags=re.I)
    return unquote(url.path)


def _ls(root: Path, annotation: Path, row: dict, images: list[Path]) -> ImageLabels:
    image = _image(root, annotation, _ls_reference(row["data"]["image"]), images)
    submissions = [entry for entry in row["annotations"] if not entry.get("was_cancelled")
                   and not entry.get("skipped")]
    if len(submissions) > 1:
        ground_truth = [entry for entry in submissions if entry.get("ground_truth")]
        if len(ground_truth) != 1:
            raise UserError("同一图像有多份 Label Studio 标注，请保留一份或指定 Ground Truth",
                            "cv_annotation_ambiguous")
        submissions = ground_truth
    result = ImageLabels(image)
    if not submissions:
        return result
    width, height = dataset.image_size(image)
    for item in submissions[0]["result"]:
        value = item["value"]
        kind = item.get("type")
        if kind == "choices":
            choices = value["choices"]
            if len(choices) != 1 or (result.choice and result.choice != choices[0]):
                raise UserError("分类需要每张图像恰好一个 Label Studio 选项", "cv_annotation_ambiguous")
            result.choice = _name(choices[0])
        elif kind in {"rectanglelabels", "polygonlabels", "brushlabels"}:
            names = value[kind]
            if len(names) != 1:
                raise UserError("每个 Label Studio 区域只能有一个类别", "cv_annotation_ambiguous")
            if (item.get("original_width", width), item.get("original_height", height)) != (width, height):
                raise UserError("Label Studio 标注尺寸与图像不一致", "cv_mask_size_mismatch")
            if item.get("image_rotation") or value.get("rotation"):
                raise UserError("暂不支持旋转的 Label Studio 图像或矩形", "cv_invalid_label")
            if kind == "rectanglelabels":
                x, y = value["x"], value["y"]
                result.labels.append(_label(names[0], corners=[
                    x * width / 100, y * height / 100, (x + value["width"]) * width / 100,
                    (y + value["height"]) * height / 100,
                ]))
            elif kind == "polygonlabels":
                result.labels.append(_label(names[0], points=[
                    [x * width / 100, y * height / 100] for x, y in value["points"]
                ]))
            elif value.get("format") == "rle":
                result.labels.append(_label(names[0]) | {"rle": value["rle"]})
            else:
                raise UserError("Label Studio 画刷标注需要 RLE 格式", "cv_invalid_label")
    return result


def _read(root: Path, format_name: str, cancel=None) -> tuple[list[ImageLabels], list[Path]]:
    images = dataset._images(root)
    found: list[ImageLabels] = []
    files = []
    for kind, path, doc in _documents(root):
        check_cancel(cancel)
        if kind != format_name:
            continue
        files.append(path)
        try:
            if kind == "voc":
                found.append(ImageLabels(_image(root, path, doc.findtext("filename"), images), _voc(doc)))
            elif kind == "labelme":
                found.append(_labelme_image(root, path, doc, images))
            elif kind == "cvat":
                found.extend(ImageLabels(_image(root, path, item.attrib["name"], images), _cvat(item))
                             for item in doc.findall("image"))
            else:
                found.extend(_ls(root, path, row, images) for row in doc)
        except (TypeError, ValueError, KeyError, IndexError, AttributeError) as error:
            raise UserError(f"标注文件结构无效：{path.name}", "cv_invalid_label") from error
    if len({entry.path for entry in found}) != len(found):
        raise UserError("同一图像匹配到多条标注记录", "cv_annotation_ambiguous")
    if not found:
        raise UserError("没有找到对应格式的图像标注", "cv_no_annotations")
    return found, files


def _classes(rows: list[ImageLabels], task_type: str) -> list[str]:
    if task_type == "image_classification":
        return sorted({row.choice for row in rows if row.choice is not None})
    return sorted({label["name"] for row in rows for label in row.labels
                   if task_type not in SEGMENTATION or label.get("points") or "rle" in label})


def inspect(root: Path, kind: str, task_type: str) -> tuple[list[Path], int, list[str], int]:
    entries, files = _read(root, kind)
    names = _classes(entries, task_type)
    count = sum(bool(_classes([entry], task_type)) for entry in entries)
    return [entry.path for entry in entries], len(files), names, count


def _decode_rle(values: list[int], width: int, height: int) -> np.ndarray:
    # Label Studio brush uses a bit-packed RLE stream of interleaved RGBA bytes.
    data = bytes(values)
    offset = 0

    def bits(count: int) -> int:
        nonlocal offset
        position, lead = divmod(offset, 8)
        offset += count
        if offset > len(data) * 8:
            raise ValueError("Truncated RLE")
        number = int.from_bytes(data[position:(offset + 7) // 8])
        return (number >> (-offset % 8)) & ((1 << count) - 1)

    size, word = bits(32), bits(5) + 1
    lengths = [bits(4) + 1 for _ in range(4)]
    if size != width * height * 4 or word != 8 or size > 128_000_000:
        raise ValueError("Invalid brush dimensions")
    result = np.empty(size, dtype=np.uint8)
    cursor = 0
    while cursor < size:
        repeated = bits(1)
        end = cursor + 1 + bits(lengths[bits(2)])
        if end > size:
            raise ValueError("Invalid run length")
        if repeated:
            result[cursor:end] = bits(word)
        else:
            result[cursor:end] = [bits(word) for _ in range(end - cursor)]
        cursor = end
    return result.reshape(height, width, 4)[:, :, 3]


def _objects(entry: ImageLabels, names: list[str], task_type: str) -> tuple[list[dict], np.ndarray | None]:
    width, height = dataset.image_size(entry.path)
    objects = []
    mask = None
    if task_type == "semantic_segmentation":
        if len(names) > 255 or width * height > 32_000_000:
            raise UserError("语义标签图尺寸或类别数超出支持范围", "cv_invalid_mask")
        mask = np.zeros((height, width), dtype=np.uint8)
    for item in entry.labels:
        if item["name"] not in names or (task_type in SEGMENTATION and item["corners"]):
            continue
        class_id = names.index(item["name"])
        if "rle" in item:
            binary = _decode_rle(item["rle"], width, height)
            if mask is not None:
                mask[binary > 0] = class_id + 1
            for obj in dataset._mask_objects(entry.path, task_type, (binary > 0).astype(np.uint8) * 255):
                objects.append(dataset._object(class_id, obj["bbox"], obj["polygon"], len(objects) + 1))
            continue
        points = item["points"]
        if points:
            if len(points) < 3 or not all(math.isfinite(value) for point in points for value in point):
                raise ValueError("Invalid polygon")
            points = [[min(width, max(0, x)), min(height, max(0, y))] for x, y in points]
            xx, yy = zip(*points, strict=True)
            corners = [min(xx), min(yy), max(xx), max(yy)]
            if abs(cv2.contourArea(np.asarray(points, dtype=np.float32))) == 0:
                continue
        else:
            corners = item["corners"]
        if not all(math.isfinite(value) for value in corners):
            raise ValueError("Invalid box")
        x1, y1, x2, y2 = [min(bound, max(0, value))
                          for value, bound in zip(corners, (width, height, width, height), strict=True)]
        if x1 >= x2 or y1 >= y2:
            continue
        if mask is not None and points:
            cv2.fillPoly(mask, [np.asarray(points).round().astype(np.int32)], class_id + 1)
        objects.append(dataset._object(class_id, [x1, y1, x2 - x1, y2 - y1], points, len(objects) + 1))
    return objects, mask


def import_local(workshop: Path, root: Path, kind: str, *, task_type: str, group_by: str,
                 group_pattern: str | None, progress, cancel) -> tuple[dict, dict]:
    entries, files = _read(root, kind, cancel)
    names = _classes(entries, task_type)
    if not names:
        raise UserError("标注格式中没有与任务匹配的真实标签", "cv_no_annotations")

    def samples(working: Path):
        for index, entry in enumerate(entries, 1):
            check_cancel(cancel)
            relative = entry.path.relative_to(root)
            groups = {"group": dataset._group(relative, group_by, group_pattern)}
            if split := dataset._source_split(relative):
                groups["source_split"] = split
            label = names.index(entry.choice) if entry.choice in names else None
            try:
                if entry.embedded:
                    target = working / "embedded.png"
                    with Image.open(BytesIO(base64.b64decode(entry.embedded, validate=True))) as image:
                        image.convert("RGB").save(target)
                    entry = replace(entry, path=target)
                objects, mask = ([], None) if task_type == "image_classification" else _objects(entry, names, task_type)
            except (ValueError, TypeError, KeyError, OverflowError, OSError) as error:
                raise UserError(f"标注几何无效：{relative}", "cv_invalid_label") from error
            yield Sample(entry.path, relative.as_posix(), groups, objects=objects, label=label, mask=mask,
                         labelled=bool(objects or mask is not None or label is not None))
            if index % 25 == 0 or index == len(entries):
                progress(0.05 + 0.85 * index / len(entries), f"导入 {index}/{len(entries)}")

    provenance = {"kind": "local", "path": str(root), "files": [
        {"file": path.relative_to(root).as_posix(), "sha256": dataset.file_digest(path)} for path in files]}
    with TemporaryDirectory(prefix="yzpt-cv-local-") as temp:
        manifest, revision = collect(workshop, samples(Path(temp)), task_type=task_type, names=names,
                                     data_format=kind, provenance=provenance, cancel=cancel, source="import")
    manifest.update(group_by=group_by, group_pattern=group_pattern)
    if task_type != "image_classification" and not dataset.has_effective_objects(revision):
        raise UserError("数据集中没有有效标注，未创建数据集", "cv_no_annotations")
    return manifest, revision
