"""Mask2Former image-series inference in cv-train; no application imports."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path


def morphology(masks, scale: float, method: str) -> dict:
    import cv2
    import numpy as np

    masks = np.asarray(masks, dtype=bool)
    masks = masks[np.any(masks, axis=(1, 2))] if len(masks) else masks
    keys = ("projected_leaf_area", "average_leaf_area", "diameter", "perimeter", "compactness", "stockiness")
    if not len(masks):
        return {"leaf_count": 0, **dict.fromkeys(keys), "qc": "empty_segmentation", "overlap_pixels": 0}
    overlap = int((masks.sum(axis=0) > 1).sum())
    combined = np.logical_xor.reduce(masks) if method == "xor_boundary_pixels" else np.any(masks, axis=0)
    contours, _ = cv2.findContours(combined.astype("uint8"), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return {"leaf_count": len(masks), **dict.fromkeys(keys), "qc": "empty_combined_mask",
                "overlap_pixels": overlap}
    points = np.unique(np.concatenate([c.reshape(-1, 2) for c in contours]), axis=0)
    hull = cv2.convexHull(points.astype("float32")).reshape(-1, 2)
    hull_area = float(cv2.contourArea(hull))
    area = float(combined.sum()) * scale**2
    perimeter = (len(points) if method == "xor_boundary_pixels"
                 else sum(cv2.arcLength(c, True) for c in contours)) * scale
    vertices = hull.astype("float64")
    diameter = float(np.sqrt(((vertices[:, None] - vertices[None, :]) ** 2).sum(axis=-1).max())) * scale
    return {"leaf_count": len(masks), "projected_leaf_area": area,
            "average_leaf_area": float(masks.sum(axis=(1, 2)).mean()) * scale**2,
            "diameter": diameter, "perimeter": perimeter,
            "compactness": area / (hull_area * scale**2) if hull_area else None,
            "stockiness": 4 * float(np.pi) * area / perimeter**2 if perimeter else None,
            "overlap_pixels": overlap,
            "qc": "degenerate_hull" if not hull_area else ("overlapping_instances" if overlap else "ok")}


def loading_issues(loading: dict, backbone_type: str) -> dict:
    """Only accept the upstream Swin v4 -> v5 non-feature state migration."""
    issues = {key: list(loading.get(key) or [])
              for key in ("missing_keys", "unexpected_keys", "mismatched_keys", "error_msgs")}
    if backbone_type == "SwinBackbone":
        # SwinBackbone itself declares swin.layernorm.* ignorable. It consumes the
        # pre-norm reshaped_hidden_states, never SwinModel.last_hidden_state.
        prefix = "model.pixel_level_module.encoder.swin."
        issues["missing_keys"] = [key for key in issues["missing_keys"]
                                  if key not in {prefix + "layernorm.weight", prefix + "layernorm.bias"}]
        # These deterministic indices moved into SwinRelativePositionBias. The
        # caller additionally checks every old tensor equals its regenerated value.
        pattern = re.escape(prefix) + r"encoder\.layers\.\d+\.blocks\.\d+\.attention\.self\.relative_position_index"
        issues["unexpected_keys"] = [key for key in issues["unexpected_keys"]
                                     if not re.fullmatch(pattern, key)]
    return {key: value for key, value in issues.items() if value}


def run(request: dict, emit, cancelled) -> None:
    import numpy as np
    import torch
    import transformers
    from PIL import Image
    from transformers import Mask2FormerForUniversalSegmentation, Mask2FormerImageProcessor

    rows, recipe = request["rows"], request["recipe"]
    spec = recipe["request"]
    folder = Path(request["output"])
    (folder / "masks").mkdir(exist_ok=True)
    (folder / "previews").mkdir(exist_ok=True)
    device = "cuda:0" if request["device"] in {"0", "cuda:0"} else "cpu"
    torch.manual_seed(0)
    if device.startswith("cuda"):
        torch.backends.cudnn.benchmark = False
    processor = Mask2FormerImageProcessor.from_pretrained(spec["model_dir"], local_files_only=True)
    processor.do_normalize = processor.do_resize = processor.do_rescale = True
    model, loading = Mask2FormerForUniversalSegmentation.from_pretrained(
        spec["model_dir"], local_files_only=True, use_safetensors=True, output_loading_info=True)
    backbone = model.model.pixel_level_module.encoder
    issues = loading_issues(loading, type(backbone).__name__)
    report = {"loading": loading, "unresolved": issues, "verified_position_buffers": []}
    (folder / "checkpoint-loading.json").write_text(json.dumps(report, indent=2, default=list), "utf-8")
    if issues:
        raise ValueError("检查点存在未匹配的推理参数，详见 checkpoint-loading.json")
    if loading.get("unexpected_keys"):
        import safetensors

        with safetensors.safe_open(Path(spec["model_dir"]) / "model.safetensors", framework="pt") as checkpoint:
            for key in loading["unexpected_keys"]:
                original = key.replace(".encoder.swin.", ".encoder.", 1)
                module = key.replace(".self.relative_position_index", ".relative_position_bias")
                actual = model.get_submodule(module).relative_position_index
                if not torch.equal(checkpoint.get_tensor(original).reshape(-1), actual.cpu().reshape(-1)):
                    raise ValueError("检查点的位置索引与当前实现不一致，不能忽略")
                report["verified_position_buffers"].append(original)
    report["compatibility"] = "Swin backbone final norm is unused; legacy position indices verified equal"
    (folder / "checkpoint-loading.json").write_text(json.dumps(report, indent=2, default=list), "utf-8")
    model = model.eval().to(device)
    preview_indices = set(np.linspace(0, len(rows) - 1, min(16, len(rows)), dtype=int).tolist())
    qc_counts: dict[str, int] = {}
    preview_rows = []
    with (folder / "phenotypes.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = None
        for index, row in enumerate(rows):
            if cancelled():
                raise KeyboardInterrupt
            path = Path(row["path"])
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != row["sha256"]:
                    raise ValueError(f"图像已改变：{path.name}")
            with Image.open(path) as raw:
                rgb = raw.convert("RGB")
            inputs = processor(images=[rgb], return_tensors="pt").to(device)
            with torch.inference_mode():
                outputs = model(**inputs)
            prediction = processor.post_process_instance_segmentation(
                outputs, threshold=spec["threshold"], mask_threshold=spec["mask_threshold"],
                overlap_mask_area_threshold=spec["overlap_threshold"],
                target_sizes=[(rgb.height, rgb.width)], return_binary_maps=True)[0]
            info = prediction["segments_info"]
            masks = prediction["segmentation"].cpu().numpy().astype(bool) if info \
                else np.zeros((0, rgb.height, rgb.width), dtype=bool)
            if masks.ndim != 3 or masks.shape[0] != len(info):
                raise ValueError("模型实例掩膜与实例列表不一致")
            traits = morphology(masks, spec["pixel_size_cm"], spec["morphology"])
            stem = f"{index:06d}"
            np.savez_compressed(folder / "masks" / f"{stem}.npz", masks=masks,
                                scores=np.array([s["score"] for s in info]),
                                labels=np.array([s["label_id"] for s in info]))
            record = {k: row[k] for k in ("file_name", "subject", "group", "time", "sha256")}
            record.update(traits)
            record["mask_file"] = f"masks/{stem}.npz"
            if writer is None:
                writer = csv.DictWriter(stream, fieldnames=list(record))
                writer.writeheader()
            writer.writerow(record)
            stream.flush()
            qc_counts[traits["qc"]] = qc_counts.get(traits["qc"], 0) + 1
            if index in preview_indices:
                canvas = np.array(rgb).copy()
                rng = np.random.default_rng(0)
                for mask in masks:
                    color = rng.integers(40, 256, 3)
                    canvas[mask] = (canvas[mask] * 0.45 + color * 0.55).astype("uint8")
                # Side-by-side raw and overlay permits an actual visual QC.
                preview = Image.new("RGB", (rgb.width * 2, rgb.height), "white")
                preview.paste(rgb, (0, 0))
                preview.paste(Image.fromarray(canvas), (rgb.width, 0))
                preview.save(folder / "previews" / f"{stem}.png")
                preview_rows.append(record | {"preview_file": f"previews/{stem}.png"})
            emit("progress", value=(index + 1) / len(rows), message=f"图像表型 {index + 1}/{len(rows)}")
    (folder / "previews.json").write_text(json.dumps(preview_rows, ensure_ascii=False, indent=2), "utf-8")
    versions = {"torch": torch.__version__, "transformers": transformers.__version__,
                "device": device, "seed": 0}
    (folder / "environment.json").write_text(json.dumps(versions, indent=2), "utf-8")
    emit("result", image_count=len(rows), qc=qc_counts, environment=versions)
