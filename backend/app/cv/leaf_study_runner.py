"""Leaf-only SAM research adapter. Runs only in the separately installed CV runtime."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path


def filter_masks(masks, image, color_mode):
    """Williams/PhenoAssistant color, whole-plant, shape and nested-mask filters."""
    import cv2
    import numpy as np

    if not masks:
        return []
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV if color_mode == "reference_bgr" else cv2.COLOR_RGB2HSV)
    colors = np.asarray([hsv[m["segmentation"]].mean(axis=0) for m in masks])
    green = (colors[:, 0] < 75) & (colors[:, 0] > 35) & (colors[:, 1] > 35)
    if not green.any():
        green = (colors[:, 0] < 100) & (colors[:, 0] > 35) & (colors[:, 1] > 35)
    masks = [m for m, keep in zip(masks, green, strict=True) if keep]
    if len(masks) > 2:
        union = np.logical_or.reduce([m["segmentation"] for m in masks])
        masks = [m for m in masks if m["segmentation"].sum() / union.sum() < 0.9]
    shaped = []
    for mask in masks:
        contours, _ = cv2.findContours(mask["segmentation"].astype("uint8") * 255, 1, 2)
        if not contours:
            continue
        contour = max(contours, key=len)
        _, radius = cv2.minEnclosingCircle(contour)
        if radius and cv2.contourArea(contour) / (np.pi * radius**2) > 0.1:
            shaped.append(mask)
    if not shaped:
        return []
    counts = np.sum([m["segmentation"] for m in shaped], axis=0)

    def subset(big, small):
        return np.logical_and(big, small).sum() / small.sum() > 0.9

    too_big = []
    for i, small in enumerate(shaped):
        if i in too_big:
            continue
        for j, big in enumerate(shaped):
            if i == j or j in too_big:
                continue
            if subset(big["segmentation"], small["segmentation"]) and counts[big["segmentation"]].mean() > 1.5:
                too_big.append(j)
    result = shaped.copy()
    # Preserve the reference's first-index skip explicitly for reproducibility.
    for index in sorted(too_big, reverse=True)[1:]:
        big = result[index]["segmentation"]
        submasks = np.zeros(big.shape)
        for j, other in enumerate(result):
            if j != index and subset(big, other["segmentation"]):
                submasks += other["segmentation"]
        if np.logical_and(big, submasks > 0).sum() / big.sum() > 0.9:
            del result[index]
    return result


def run(request, emit, cancelled):
    import cv2
    import numpy as np
    import torch
    from PIL import Image
    from segment_anything import SamAutomaticMaskGenerator, sam_model_registry

    rows, recipe = request["rows"], request["recipe"]
    spec, folder = recipe["request"], Path(request["output"])
    for directory in ("masks", "previews"):
        (folder / directory).mkdir(exist_ok=True)
    device = "cuda:0" if request["device"] in {"0", "cuda:0"} else "cpu"
    torch.manual_seed(0)
    model = sam_model_registry[spec["model_type"]](checkpoint=spec["checkpoint"])
    model.to(device=device).eval()
    generator = SamAutomaticMaskGenerator(
        model, points_per_side=spec["points_per_side"], points_per_batch=spec["points_per_batch"],
        pred_iou_thresh=spec["pred_iou_threshold"], stability_score_thresh=spec["stability_threshold"],
        crop_n_layers=spec["crop_layers"], crop_n_points_downscale_factor=2,
        min_mask_region_area=spec["min_mask_region_area"])
    output, qc = [], {}
    for index, row in enumerate(rows):
        if cancelled():
            emit("cancelled")
            return
        data = Path(row["path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("Input changed after manifest freeze")
        rgb = np.asarray(Image.open(row["path"]).convert("RGB"))
        height, width = rgb.shape[:2]
        image = cv2.resize(rgb, None, fx=spec["resize_factor"], fy=spec["resize_factor"])
        with torch.inference_mode():
            candidates = generator.generate(image)
        selected = filter_masks(candidates, image, spec["color_mode"])
        masks = np.asarray([cv2.resize(m["segmentation"].astype("uint8"), (width, height),
                            interpolation=cv2.INTER_NEAREST).astype(bool) for m in selected])
        counts = masks.sum(axis=0) if len(masks) else np.zeros((height, width), dtype="uint8")
        union, xor = counts > 0, counts % 2 == 1
        overlap = int((counts > 1).sum())
        status = "empty_segmentation" if not len(masks) else "overlapping_instances" if overlap else "ok"
        qc[status] = qc.get(status, 0) + 1
        values = {**row["metadata"], "file_name": row["file_name"], "sha256": row["sha256"],
                  "width": width, "height": height, "leaf_count": len(masks),
                  "projected_leaf_area": int((xor if spec["mask_merge"] == "xor" else union).sum()) if len(masks) else None,
                  "pla_union_px2": int(union.sum()) if len(masks) else None,
                  "pla_xor_px2": int(xor.sum()) if len(masks) else None,
                  "overlap_pixels": overlap, "qc": status}
        output.append(values)
        np.savez_compressed(folder / "masks" / f"{index:04d}.npz", masks=masks,
                            image_sha256=row["sha256"], file_name=row["file_name"])
        preview = rgb.copy()
        preview[union] = (0.55 * preview[union] + 0.45 * np.array([30, 220, 110])).astype("uint8")
        for m in masks:
            contours, _ = cv2.findContours(m.astype("uint8"), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(preview, contours, -1, (255, 210, 40), 3)
        # Keep original pixels beside artificial overlay colors for human and model QC.
        picture = Image.new("RGB", (width * 2, height))
        picture.paste(Image.fromarray(rgb), (0, 0))
        picture.paste(Image.fromarray(preview), (width, 0))
        picture.thumbnail((1600, 1000))
        picture.save(folder / "previews" / f"{index:04d}_{Path(row['file_name']).stem}.png")
        emit("progress", value=(index + 1) / len(rows), message=f"叶片分割 {index + 1}/{len(rows)}")
        del candidates, selected, masks
    with (folder / "phenotypes.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(output[0]))
        writer.writeheader()
        writer.writerows(output)
    summary = {"image_count": len(rows), "qc": qc, "device": device, "torch": torch.__version__,
               "warnings": ["PLA 为原图像素面积，未做物理尺度标定；相关性不等于独立预测精度。"],
               "mask_merge": spec["mask_merge"], "color_mode": spec["color_mode"],
               "nested_filter": "reference_skip_first", "area_unit": "pixel²"}
    summary["preview_layout"] = "left_original_right_overlay"
    (folder / "segmentation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), "utf-8")
    emit("result", **summary)
