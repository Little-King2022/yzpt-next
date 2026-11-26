"""Job-side preparation and independent evaluation of frozen DINOv3 heads."""

from __future__ import annotations

import json
from pathlib import Path

from ..core import UserError, now
from . import dataset, runtime
from .embeddings import (
    DEFAULT_REPO,
    FeatureSpec,
    embed_items,
    image_subset,
    resolve_base,
    spec_for_base,
    validate_repo,
)


def recipe_spec(recipe: dict) -> FeatureSpec:
    return FeatureSpec(repo_id=recipe["base_repo"], revision=recipe.get("base_revision"),
                       source=recipe.get("base_source"), imgsz=recipe["imgsz"], batch=min(recipe["batch"], 8))


def validate_recipe(recipe: dict) -> None:
    validate_repo(recipe.get("base_repo") or DEFAULT_REPO)
    hyper = recipe["hyperparameters"]
    if recipe["imgsz"] % 16:
        raise UserError("DINOv3 输入尺寸必须是 16 的倍数", "cv_dinov3_size")
    if recipe.get("base_file") not in (None, "model.safetensors"):
        raise UserError("DINOv3 底座使用 model.safetensors", "cv_dinov3_weights")
    for key, default, minimum in (("lr0", 0.001, 1e-8), ("weight_decay", 0.01, 0)):
        value = hyper.get(key, default)
        if type(value) not in (int, float) or not minimum <= value <= 1:
            raise UserError(f"训练参数 {key} 超出范围", "cv_invalid_hyperparameter")


def prepare_training(root: Path, run_dir: Path, params: dict, progress, cancel) -> tuple[dict, dict]:
    from .jobs import _documents

    recipe = params["recipe"]
    snapshot, split = _documents(root, params)
    resume = bool(params.get("resume"))
    manifest = run_dir / "run.json"
    if resume:
        if not (run_dir / "train/weights/last.pt").is_file():
            raise UserError("没有可续训的检查点", "cv_checkpoint_missing", 409)
        original = dataset.read_document(manifest)
        if any(original[key] != params[key] for key in ("snapshot_sha256", "split_sha256")):
            raise UserError("续训的数据快照或划分已变化", "cv_dinov3_resume_mismatch", 409)
        spec = spec_for_base(original["base"]).model_copy(update={"batch": min(recipe["batch"], 8)})
        expected = original["base"]
    else:
        spec = recipe_spec(recipe)
        expected = None
    progress(0.01, "检查 DINOv3 底座授权")
    resolved = resolve_base(spec, expected, cancel=cancel)
    semantic = params["task_type"] == "semantic_segmentation"
    images = image_subset(snapshot, split, ("train", "val"))
    base, entries, counts = embed_items(
        root, images, spec, run_dir / "logs" / params["_job_id"] / "features",
        device=params["runner_device"], patches=semantic, cancel=cancel, resolved=resolved,
        progress=lambda value, label: progress(0.03 + 0.4 * value, label),
    )
    subsets = {"train": [], "val": []}
    for image in images:
        item = entries[image["id"]].copy()
        if semantic:
            if image.get("mask"):
                dataset.semantic_label_map(root, image)
                mask_path = root / image["mask"]["blob"]
            else:
                label = dataset.store_label_map(root, dataset.semantic_label_map(root, image))
                mask_path = root / label["blob"]
            item.update(mask=str(mask_path), height=image["height"], width=image["width"])
        else:
            item["label"] = image["label"]
        subsets[split["assignment"][image["id"]]].append(item)
    if not all(subsets.values()):
        raise UserError("训练集和验证集均须包含图像", "cv_empty_training")
    labels = ["background", *snapshot["classes"]] if semantic else snapshot["classes"]
    if not resume:
        dataset.write_document(manifest, {
            "training_run_id": params["training_run_id"], "base": base, "recipe": recipe,
            "snapshot_sha256": params["snapshot_sha256"], "split_sha256": params["split_sha256"],
            "created_at": now(),
        })
    request = {"device": params["runner_device"], "project": str(run_dir), "resume": resume,
               "base_dir": str(resolved[1]), "base": base, "subsets": subsets,
               "state": {"base": base, "features": base["features"], "recipe": recipe,
                         "labels": labels, "semantic": semantic, "preprocessing": base["preprocessing"]}}
    return base, request | {"cache_counts": counts}


def resolve_candidate_base(candidate: dict, cancel) -> Path:
    base = candidate["base"]
    return resolve_base(spec_for_base(base), base, cancel=cancel)[1]


def classification_scores(items: list[dict], engine: str) -> dict:
    return {"top1": sum(item[engine] == item["truth"] for item in items) / len(items),
            "top5": sum(item[f"{engine}_top5"] for item in items) / len(items)}


def evaluate_classification(root: Path, params: dict, progress, cancel, snapshot: dict, split: dict) -> dict:
    from .jobs import _relay, cv2_rgb
    from .onnx_probe import ProbeModel

    candidate, identifier = params["candidate"], params["evaluation_id"]
    directory = root / "runs" / candidate["training_run_id"] / "evaluations" / identifier
    images = image_subset(snapshot, split, ("test",))
    if not images:
        raise UserError("测试集为空", "cv_empty_test")
    path = directory / "dataset.json"
    dataset.write_document(path, {"items": [
        {"image_id": item["id"], "image": str(root / item["blob"]), "label": item["label"],
         "group": item["groups"].get(split["group_key"])} for item in images
    ]})
    onnx = root / candidate["onnx_rel"]
    base_dir = resolve_candidate_base(candidate, cancel)
    result = runtime.run_operation("dinov3_classification_eval", {
        "base_dir": str(base_dir), "weights": str(root / candidate["weights_rel"]), "onnx": str(onnx),
        "data": str(path), "device": params["runner_device"],
    }, directory / "logs", cancel=cancel, on_message=_relay(
        lambda value, message: progress(0.05 + 0.8 * value, message),
    ))
    items = result["images"]
    by_id = {item["image_id"]: item for item in items}
    progress(0.88, "应用推理对拍")
    app = ProbeModel(onnx, candidate["task_type"], candidate["classes"], candidate["preprocessing"], "dinov3")
    agreements, correct = [], 0
    for image in images[:max(1, params["max_prediction_images"])]:
        if cancel is not None and cancel.is_set():
            raise UserError("已取消", "cancelled")
        idx = int(app.classification(cv2_rgb(root / image["blob"]))[0])
        agreements.append(idx == by_id[image["id"]]["torch"])
        correct += int(idx == image["label"])
    eager, exported = classification_scores(items, "torch"), classification_scores(items, "onnx")
    delta = abs(eager["top1"] - exported["top1"])
    agreement = sum(agreements) / len(agreements)
    max_delta = max(item["max_logit_delta"] for item in items)
    groups: dict[str, list[dict]] = {}
    for item in items:
        groups.setdefault(str(item["group"]), []).append(item)
    report = {"id": identifier, "candidate_id": candidate["id"], "split_id": params["split_id"],
              "split_sha256": params["split_sha256"], "test_images": len(items),
              "test_groups": split["group_counts"]["test"], "metrics": eager, "onnx_metrics": exported,
              "per_group": {key: {"n": len(values), **classification_scores(values, "torch")}
                            for key, values in groups.items()} if len(groups) <= 100 else {},
              "parity": {"onnx_top1_delta": delta, "app_top1": correct / len(agreements),
                         "app_images": len(agreements), "app_top1_agreement": agreement,
                         "max_logit_delta": max_delta,
                         "passed": delta <= 0.02 and agreement >= 0.99 and max_delta <= 0.01},
              "failures": [{"image_id": item["image_id"], "predicted": item["torch"], "truth": item["truth"]}
                           for item in items if item["torch"] != item["truth"]][:20],
              "created_at": now()}
    report_path = directory / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    relative = report_path.relative_to(root).as_posix()
    return {"op": "evaluate", "evaluation": report | {"report_rel": relative}, "files": [relative]}
