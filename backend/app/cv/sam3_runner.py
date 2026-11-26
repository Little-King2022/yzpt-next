"""SAM 3 inference in the isolated cv-train interpreter."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterator
from pathlib import Path
from time import perf_counter

MAX_GPU_BYTES = 11 * 1024**3
MAX_MASK_SIDE = 1536
MAX_IMAGE_PIXELS = 64_000_000


def _crop_for_box(bbox: list[float], width: int, height: int) -> tuple[int, int, int, int]:
    x, y, w, h = bbox
    dx, dy = max(16, w / 4), max(16, h / 4)
    return (
        max(0, math.floor(x - dx)),
        max(0, math.floor(y - dy)),
        min(width, math.ceil(x + w + dx)),
        min(height, math.ceil(y + h + dy)),
    )


def _tiles(width: int, height: int, size: int) -> Iterator[tuple[int, int, int, int]]:
    # Partial edge tiles retain the same source pixel scale.
    for y in range(0, height, size):
        for x in range(0, width, size):
            yield x, y, min(x + size, width), min(y + size, height)


def _xyxy(bbox: list[float], x: int, y: int) -> list[float]:
    left, top, w, h = bbox
    return [left - x, top - y, left + w - x, top + h - y]


def _scaled_size(width: int, height: int) -> tuple[int, int]:
    factor = min(1, MAX_MASK_SIDE / max(width, height))
    return max(1, round(height * factor)), max(1, round(width * factor))


def _proposal(
    mask,
    crop: tuple[int, int, int, int],
    score: float,
    class_id: int,
    origin_id: str | None,
    output: Path,
    index: int,
) -> dict | None:
    import cv2
    import numpy as np
    from PIL import Image

    if not mask.any():
        return None
    left, top, right, bottom = crop
    width, height = right - left, bottom - top
    mask = cv2.resize(mask.astype(np.uint8), (width, height), interpolation=cv2.INTER_NEAREST)
    x, y, w, h = cv2.boundingRect(mask)
    binary = mask[y : y + h, x : x + w]
    if w == 0 or h == 0:
        return None
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contour = max(contours, key=cv2.contourArea)
    simplified = cv2.approxPolyDP(contour, 0.75, True).reshape(-1, 2)
    bbox = [left + x, top + y, w, h]
    if len(simplified) >= 3 and cv2.contourArea(simplified):
        polygon = (simplified + np.array(bbox[:2])).tolist()
    else:
        bx, by = bbox[:2]
        polygon = [[bx, by], [bx + w, by], [bx + w, by + h], [bx, by + h]]
    path = output / f"{index:08d}.png"
    Image.fromarray(binary * 255).save(path)
    return {
        "bbox": bbox,
        "polygon": polygon,
        "score": min(1.0, max(0.0, score)),
        "class_id": class_id,
        "refines": origin_id,
        "path": str(path),
        "area": int(binary.sum()),
    }


def _load_model(local: str, refine: bool, dtype):
    from transformers import Sam3Model, Sam3Processor, Sam3TrackerModel, Sam3TrackerProcessor

    model_cls = Sam3TrackerModel if refine else Sam3Model
    processor_cls = Sam3TrackerProcessor if refine else Sam3Processor
    processor = processor_cls.from_pretrained(local, local_files_only=True)
    model, loading = model_cls.from_pretrained(
        local, local_files_only=True, dtype=dtype, output_loading_info=True
    )
    if loading.get("missing_keys") or loading.get("mismatched_keys"):
        raise RuntimeError("SAM 3 权重与当前模型结构不匹配")
    return model.eval(), processor


def run(request: dict, emit: Callable, cancelled: Callable[[], bool]) -> None:
    import torch
    from PIL import Image

    if not torch.cuda.is_available():
        raise RuntimeError("SAM 3 需要可用的 CUDA")
    total = torch.cuda.get_device_properties(0).total_memory
    torch.cuda.set_per_process_memory_fraction(min(1.0, MAX_GPU_BYTES / total))
    device = torch.device("cuda:0")
    refine = request["mode"] == "refine"
    model, processor = _load_model(request["model"], refine, torch.float16)
    model = model.to(device)
    classes = {item["name"]: item for item in request["spec"]["classes"]}
    output = Path(request["output"])
    mask_dir = output.parent / "masks"
    mask_dir.mkdir(parents=True, exist_ok=True)
    proposals = {}
    count = 0
    image_seconds = []
    with torch.inference_mode():
        for index, image in enumerate(request["images"], 1):
            if cancelled():
                raise KeyboardInterrupt
            started = perf_counter()
            if image["width"] * image["height"] > MAX_IMAGE_PIXELS:
                raise ValueError("SAM 3 图像超过 6400 万像素，请先切片")
            rows = []
            width, height = image["width"], image["height"]
            with Image.open(image["path"]) as picture:
                if refine:
                    for box in image["boxes"]:
                        if cancelled():
                            raise KeyboardInterrupt
                        bbox = box["bbox"]
                        if bbox[2] <= 0 or bbox[3] <= 0:
                            continue
                        crop = _crop_for_box(bbox, width, height)
                        left, top, right, bottom = crop
                        if right <= left or bottom <= top:
                            continue
                        inputs = processor(
                            images=picture.crop(crop).convert("RGB"),
                            input_boxes=[[_xyxy(bbox, left, top)]],
                            return_tensors="pt",
                        )
                        inputs = inputs.to(device, torch.float16)
                        prediction = model(**inputs, multimask_output=True)
                        scores = prediction.iou_scores[0, 0].float().cpu()
                        best = int(scores.argmax())
                        if float(scores[best]) >= request["confidence"]:
                            mask = _resize_mask(
                                prediction.pred_masks[0, 0, best],
                                _scaled_size(right - left, bottom - top),
                                request["mask_threshold"],
                            )
                            row = _proposal(
                                mask,
                                crop,
                                float(scores[best]),
                                box["class_id"],
                                box["id"],
                                mask_dir,
                                count,
                            )
                            if row is not None:
                                rows.append(row)
                                count += 1
                        del inputs, prediction
                else:
                    size = request["spec"].get("tile_size") or 1536
                    for crop in _tiles(width, height, size):
                        picture_tile = picture.crop(crop).convert("RGB")
                        tile_rows = _concepts(
                            torch,
                            model,
                            processor,
                            device,
                            picture_tile,
                            crop,
                            request,
                            image["id"],
                            classes,
                            cancelled,
                        )
                        for mask, score, class_id in tile_rows:
                            row = _proposal(mask, crop, score, class_id, None, mask_dir, count)
                            if row is not None:
                                rows.append(row)
                                count += 1
            proposals[image["id"]] = rows
            torch.cuda.synchronize(device)
            image_seconds.append(perf_counter() - started)
            emit(
                "progress",
                value=index / len(request["images"]),
                message=f"SAM 3 标注 {index}/{len(request['images'])}",
            )
    if cancelled():
        raise KeyboardInterrupt
    output.write_text(json.dumps(proposals, ensure_ascii=True), "utf-8")
    emit("result", proposals=count, torch_peak_bytes=torch.cuda.max_memory_reserved(0),
         image_seconds=image_seconds)


def _resize_mask(logits, size: tuple[int, int], threshold: float):
    from torch.nn.functional import interpolate

    # Upsample one probability map at a time on CPU, with bounded output dimensions.
    logits = logits.float().cpu()
    return (
        interpolate(logits.sigmoid()[None, None], size=size, mode="bilinear", align_corners=False)[
            0, 0
        ]
        > threshold
    ).numpy()


def _concepts(
    torch,
    model,
    processor,
    device,
    tile,
    crop: tuple[int, int, int, int],
    request: dict,
    image_id: str,
    classes: dict,
    cancelled: Callable[[], bool],
):
    left, top, right, bottom = crop
    size = _scaled_size(tile.width, tile.height)
    vision = None
    concepts = (
        (index, prompt)
        for index, name in enumerate(request["classes"])
        for prompt in (classes[name]["prompt"], *classes[name]["alternative_prompts"])
    )
    for index, prompt in concepts:
        if cancelled():
            raise KeyboardInterrupt
        boxes, labels = [], []
        for exemplar in request["exemplars"]:
            if exemplar["image_id"] == image_id and exemplar["class_id"] == index:
                x1, y1, x2, y2 = _xyxy(exemplar["bbox"], left, top)
                x1, y1, x2, y2 = (
                    max(0, x1),
                    max(0, y1),
                    min(right - left, x2),
                    min(bottom - top, y2),
                )
                if x1 < x2 and y1 < y2:
                    boxes.append([x1, y1, x2, y2])
                    labels.append(int(exemplar["positive"]))
        visual = {"input_boxes": [boxes], "input_boxes_labels": [labels]} if boxes else {}
        inputs = processor(images=tile, text=prompt, return_tensors="pt", **visual).to(
            device, model.dtype
        )
        pixels = inputs.pop("pixel_values")
        if vision is None:
            vision = model.get_vision_features(pixels)
        prediction = model(vision_embeds=vision, **inputs)
        scores = prediction.pred_logits[0].float().sigmoid()
        if prediction.presence_logits is not None:
            scores *= prediction.presence_logits[0].float().sigmoid()
        scores = scores.cpu()
        for selected in torch.nonzero(scores > request["confidence"]).flatten().tolist():
            if cancelled():
                raise KeyboardInterrupt
            yield (
                _resize_mask(prediction.pred_masks[0, selected], size, request["mask_threshold"]),
                (float(scores[selected])),
                index,
            )
        del inputs, pixels, prediction
