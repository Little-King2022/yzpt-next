"""Worker side of `cv` Jobs. Runs inside the Job worker process of the model workshop.

Application-environment steps (download, export, ONNX parity) run here; torch steps run in the
cv-train runtime through `runtime.run_operation` as an ordinary, supervised subprocess.
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

import numpy as np

from ..core import Settings, UserError, now, uid
from . import dataset as cv_dataset
from . import runtime
from .schemas import HubDatasetSource, ProjectDatasetSource


def run(root: Path, params: dict, progress: Callable[[float, str], None], cancel) -> dict:
    operation = params["op"]
    if operation in {"image_study_leaf", "image_study_script"}:
        from .leaf_study import run as run_leaf_study

        return run_leaf_study(root, params, progress, cancel)
    if operation in {"image_study_extract", "image_study_analyze"}:
        from .image_study import run as run_study

        return run_study(root, params, progress, cancel)
    if operation == "runtime_install":
        logs = root / "results" / "cv-runtime" / params["_job_id"]
        record = runtime.install(progress, cancel, logs)
        return {"op": operation, "runtime": record}
    if operation == "import_dataset":
        return _import(root, params, progress, cancel)
    if operation == "train":
        return _train(root, params, progress, cancel)
    if operation == "evaluate":
        return _evaluate(root, params, progress, cancel)
    if operation == "install_example":
        return _install_example(root, params, progress, cancel)
    if operation == "dinov3_features":
        from .embeddings import extract_split

        return extract_split(root, params, progress, cancel)
    if operation == "applicability":
        from .applicability import run_check

        return run_check(root, params, progress, cancel)

    if operation in {"annotation_check", "annotation_sam3"}:
        from . import annotation_jobs

        handler = annotation_jobs.checks if operation == "annotation_check" else annotation_jobs.sam
        return handler(root, params, progress, cancel)
    raise UserError("模型工坊任务类型无效", "cv_unknown_operation")


def _import(root: Path, params: dict, progress, cancel) -> dict:
    job_id, dataset_id, set_id = params["_job_id"], params["dataset_id"], params["annotation_set_id"]
    stage = root / "cache" / job_id
    stage.mkdir(parents=True, exist_ok=True)
    if params.get("project") or params.get("hub"):
        from . import hub_dataset, project_source

        with TemporaryDirectory(dir=stage, prefix="source-") as temp:
            options = {"working": Path(temp), "task_type": params["task_type"], "progress": progress, "cancel": cancel}
            if params.get("project"):
                manifest, revision = project_source.import_project(
                    root, Path(params["path"]), ProjectDatasetSource.model_validate(params["project"]), **options)
            else:
                manifest, revision = hub_dataset.import_hub(
                    Settings(Path(params["config_directory"])), root,
                    HubDatasetSource.model_validate(params["hub"]), classes=params.get("classes"), **options)
    else:
        manifest, revision = cv_dataset.import_dataset(
            root, Path(params["path"]), task_type=params["task_type"], data_format=params["data_format"],
            classes=params.get("classes"), group_by=params["group_by"],
            group_pattern=params.get("group_pattern"), progress=progress, cancel=cancel,
        )
    manifest_sha = cv_dataset.write_document(stage / "manifest.json", manifest)
    revision_sha = cv_dataset.write_document(stage / "r0001.json", revision)
    summary = cv_dataset.summarize(cv_dataset.snapshot_document(manifest, revision, {}, summary=True))
    if manifest["format"] == "unlabeled":
        summary["group_count"] = len({image["groups"]["group"] for image in manifest["images"]})
    progress(0.95, "登记数据集")
    return {
        "op": "import_dataset",
        "staged": {f"cache/{job_id}/manifest.json": f"datasets/{dataset_id}/manifest.json",
                   f"cache/{job_id}/r0001.json": f"annotations/{set_id}/r0001.json"},
        "cv_dataset": {"id": dataset_id, "manifest_rel": f"datasets/{dataset_id}/manifest.json",
                       "manifest_sha256": manifest_sha, "format": manifest["format"],
                       "group_by": manifest["group_by"],
                       "classes": manifest["classes"], "image_count": len(manifest["images"]),
                       "source_splits": sorted({image["groups"].get("source_split") for image in manifest["images"]
                                                if image["groups"].get("source_split")}),
                       "group_count": len({image["groups"]["group"] for image in manifest["images"]}),
                       **{key: summary[key] for key in ("object_count", "class_counts")}},
        "annotation": {"id": set_id, "revision": 1, "path_rel": f"annotations/{set_id}/r0001.json",
                       "sha256": revision_sha, "source": revision["source"],
                       "object_count": summary["object_count"]},
    }


def _documents(root: Path, params: dict) -> tuple[dict, dict]:
    snapshot = cv_dataset.read_document(root / params["snapshot_rel"], params["snapshot_sha256"])
    split = cv_dataset.read_document(root / params["split_rel"], params["split_sha256"])
    return snapshot, split


def _relay(progress, metrics_path: Path | None = None) -> Callable[[dict], None]:
    def relay(message: dict) -> None:
        if message.get("type") == "progress":
            progress(float(message.get("value", 0)), str(message.get("message", "")))
        elif message.get("type") == "metric" and metrics_path is not None:
            with metrics_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({key: value for key, value in message.items() if key != "type"},
                                        ensure_ascii=False) + "\n")
    return relay


SEMANTIC_MEAN = [0.485, 0.456, 0.406]
SEMANTIC_STD = [0.229, 0.224, 0.225]


def _segformer_base(params: dict, recipe: dict, run_dir: Path, progress, cancel=None) -> tuple[dict, Path]:
    """Pinned config and weights from one Hub commit, placed together as a local model folder."""
    from .hub import download

    progress(0.01, "下载底座权重")
    settings = Settings()
    weights = download(settings, recipe["base_repo"], params["base_file"], recipe.get("base_revision"),
                       lambda value, message: progress(0.01 + 0.017 * value, message),
                       cancel=cancel, source=recipe.get("base_source"))
    config = download(settings, recipe["base_repo"], "config.json", weights.revision,
                      cancel=cancel, source=weights.source)
    folder = run_dir / "base"
    folder.mkdir(parents=True, exist_ok=True)
    for item in (config, weights):
        target = folder / item.filename
        if not target.is_file() or cv_dataset.file_digest(target) != item.sha256:
            shutil.copyfile(item.path, target)
    return weights.model_dump() | {"config_sha256": config.sha256}, folder


def _train(root: Path, params: dict, progress, cancel) -> dict:
    from ..model_library import describe_onnx, detection_output_format

    recipe, job_id = params["recipe"], params["_job_id"]
    run_rel = f"runs/{params['training_run_id']}"
    run_dir = root / run_rel
    run_dir.mkdir(parents=True, exist_ok=True)
    family = recipe.get("family") or "yolo"
    dino = family == "dinov3"
    semantic = params["task_type"] == "semantic_segmentation"
    yolo_task = cv_dataset.YOLO_TASK[params["task_type"]] if family == "yolo" else None
    base = params.get("base")
    operation = "segformer_train" if semantic else "yolo_train"
    if dino:
        from .dinov3_heads import prepare_training

        operation = "dinov3_train"
        base, request = prepare_training(root, run_dir, params, progress, cancel)
    elif params.get("resume") and semantic:
        last = run_dir / "train" / "weights" / "last.pt"
        if not last.is_file():
            raise UserError("没有可续训的检查点", "cv_checkpoint_missing", 409)
        request = {"resume": str(last), "device": params["runner_device"], "workers": recipe["workers"]}
    elif semantic:
        base, base_dir = _segformer_base(params, recipe, run_dir, progress, cancel)
        snapshot, split = _documents(root, params)
        progress(0.03, "导出训练数据")
        data_dir = run_dir / "data"
        if data_dir.exists():
            shutil.rmtree(data_dir)
        data = cv_dataset.export_semantic(root, snapshot, split, data_dir, ("train", "val"))
        request = {
            "base_dir": str(base_dir), "data": str(data), "epochs": recipe["epochs"], "imgsz": recipe["imgsz"],
            "batch": recipe["batch"], "device": params["runner_device"], "seed": recipe["seed"],
            "workers": recipe["workers"], "patience": recipe["patience"], "project": str(run_dir),
            "name": "train", "hyperparameters": recipe.get("hyperparameters") or {},
        }
        (run_dir / "run.json").write_text(json.dumps({
            "training_run_id": params["training_run_id"], "base": base, "recipe": recipe,
            "snapshot_sha256": params["snapshot_sha256"], "split_sha256": params["split_sha256"],
            "created_at": now()}, ensure_ascii=False, indent=2), "utf-8")
    elif params.get("resume"):
        last = run_dir / "train" / "weights" / "last.pt"
        if not last.is_file():
            raise UserError("没有可续训的检查点", "cv_checkpoint_missing", 409)
        request = {"task": yolo_task, "resume": str(last), "imgsz": recipe["imgsz"]}
    else:
        from .hub import download

        progress(0.01, "下载底座权重")
        weights = download(Settings(), recipe["base_repo"], params["base_file"], recipe.get("base_revision"),
                           lambda value, message: progress(0.01 + 0.019 * value, message),
                           cancel=cancel, source=recipe.get("base_source"))
        base = weights.model_dump()
        snapshot, split = _documents(root, params)
        progress(0.03, "导出训练数据")
        data_dir = run_dir / "data"
        if data_dir.exists():
            shutil.rmtree(data_dir)
        data = cv_dataset.export_yolo(root, snapshot, split, data_dir, ("train", "val"))
        request = {
            "task": yolo_task, "base_weights": weights.path, "data": str(data),
            "epochs": recipe["epochs"], "imgsz": recipe["imgsz"], "batch": recipe["batch"],
            "device": params["runner_device"], "seed": recipe["seed"], "workers": recipe["workers"],
            "patience": recipe["patience"], "project": str(run_dir), "name": "train",
            "hyperparameters": recipe.get("hyperparameters") or {},
        }
        (run_dir / "run.json").write_text(json.dumps({
            "training_run_id": params["training_run_id"], "base": base, "recipe": recipe,
            "snapshot_sha256": params["snapshot_sha256"], "split_sha256": params["split_sha256"],
            "created_at": now()}, ensure_ascii=False, indent=2), "utf-8")
    result = runtime.run_operation(
        operation, request, run_dir / "logs" / job_id, cancel=cancel,
        on_message=_relay((lambda value, label: progress(0.45 + 0.5 * value, label)) if dino else progress,
                          run_dir / "metrics.jsonl"),
    )
    if base is None:
        base = json.loads((run_dir / "run.json").read_text("utf-8")).get("base")
    onnx = Path(result["onnx"])
    best = Path(result["best"])
    candidate_id = uid()
    stage = root / "cache" / job_id / "candidate"
    stage.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(onnx, stage / "model.onnx")
    shutil.copyfile(best, stage / "weights.pt")
    description = describe_onnx(stage / "model.onnx")
    import hashlib

    with (stage / "model.onnx").open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if dino:
        output_format = "semantic_logits" if semantic else "class_logits"
    elif semantic:
        output_format = "semantic_logits"
    else:
        output_format = (detection_output_format(description, len(params["classes"]))
                         if yolo_task == "detect" else None)
    status = runtime.status()
    candidate = {
        "id": candidate_id, "training_run_id": params["training_run_id"], "job_id": job_id,
        "split_id": params["split_id"], "snapshot_id": params["snapshot_id"], "family": family,
        "task_type": params["task_type"], "classes": params["classes"],
        "dir_rel": f"candidates/{candidate_id}", "onnx_rel": f"candidates/{candidate_id}/model.onnx",
        "weights_rel": f"candidates/{candidate_id}/weights.pt", "onnx_sha256": digest,
        "size_bytes": (stage / "model.onnx").stat().st_size, "input_size": [recipe["imgsz"], recipe["imgsz"]],
        "onnx_outputs": description["outputs"], "output_format": output_format,
        "val_metrics": result.get("metrics", {}), "epochs": result.get("epochs"),
        "completed_epoch": result.get("completed_epoch"), "elapsed_seconds": result.get("elapsed_seconds"),
        "base": base, "recipe": recipe,
        "runtime": {"lock_sha256": status.installed_lock_sha256, "torch": status.torch,
                    "ultralytics": status.ultralytics, "transformers": status.transformers,
                    "python": status.python},
        "created_at": now(),
    }
    if dino:
        candidate["labels"] = result["labels"]
        candidate["feature_cache"] = request["cache_counts"]
        candidate["preprocessing"] = base["preprocessing"] | {
            "output": output_format, "labels": candidate["labels"],
            "postprocess": "bilinear_logits_to_source_argmax" if semantic else "softmax",
        }
    elif semantic:
        size = recipe["imgsz"]
        candidate["labels"] = result.get("labels") or ["background", *params["classes"]]
        candidate["preprocessing"] = {
            "type": "resize", "size": size, "interpolation": "bilinear", "rgb_scale": "uint8 / 255",
            "mean": SEMANTIC_MEAN, "std": SEMANTIC_STD, "output": output_format,
            "labels": candidate["labels"], "postprocess": "bilinear_logits_to_source_argmax",
        }
    (stage / "candidate.json").write_text(json.dumps(candidate, ensure_ascii=False, indent=2), "utf-8")
    files = [f"candidates/{candidate_id}/model.onnx"]
    if (run_dir / "train" / "results.csv").is_file():
        files.append(f"{run_rel}/train/results.csv")
    progress(0.97, "登记候选模型")
    return {"op": "train", "staged": {f"cache/{job_id}/candidate": f"candidates/{candidate_id}"},
            "candidate": candidate, "files": files}


def _count_metrics(truth: dict[str, int], predicted: dict[str, int]) -> dict:
    keys = [key for key in truth if key in predicted]
    if not keys:
        return {"n": 0}
    observed = np.asarray([truth[key] for key in keys], dtype=float)
    estimate = np.asarray([predicted[key] for key in keys], dtype=float)
    error = estimate - observed
    result = {"n": len(keys), "mae": float(np.abs(error).mean()), "rmse": float(math.sqrt((error ** 2).mean())),
              "bias": float(error.mean()), "truth_total": int(observed.sum()), "predicted_total": int(estimate.sum())}
    variance = float(((observed - observed.mean()) ** 2).sum())
    result["r2"] = float(1 - (error ** 2).sum() / variance) if variance > 0 else None
    return result


def _app_detection_counts(onnx: Path, images: list[dict], classes: list[str], size: int, conf: float,
                          iou: float, output_format: str | None, cancel) -> dict[str, int]:
    """Counts from the application's own ONNX Runtime decoding, for parity with the runner."""
    import onnxruntime as ort
    from PIL import Image

    from ..legacy_models.inference import decode, nms
    from ..phenotyping.detection import letterbox

    session = ort.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name
    counts = {}
    for item in images:
        if cancel is not None and cancel.is_set():
            raise UserError("已取消", "cancelled")
        with Image.open(item["path"]) as picture:
            rgb = np.asarray(picture.convert("RGB"))
        blob, ratio, dx, dy = letterbox(rgb, size)
        output = session.run(None, {name: blob})[0]
        rows = decode(output, classes, ratio, dx, dy, rgb.shape[1], rgb.shape[0], conf, output_format)
        counts[item["image_id"]] = len(nms(rows, conf, iou))
    return counts


def _app_classification(onnx: Path, images: list[dict], labels: dict[str, int], size: int, cancel) -> float:
    import onnxruntime as ort
    from PIL import Image

    from ..legacy_models.inference import classification_tensor

    session = ort.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name
    correct = 0
    for item in images:
        if cancel is not None and cancel.is_set():
            raise UserError("已取消", "cancelled")
        with Image.open(item["path"]) as picture:
            rgb = np.asarray(picture.convert("RGB"))
        tensor = classification_tensor(rgb, {"type": "resize_shorter_center_crop", "size": size})
        output = np.asarray(session.run(None, {name: tensor})[0]).reshape(-1)
        correct += int(int(output.argmax()) == labels[item["image_id"]])
    return correct / max(len(images), 1)


def _app_semantic_agreement(onnx: Path, images: list[dict], preprocessing: dict, cancel) -> list[float]:
    """Pixel agreement of the application's ONNX decoder with the runner's PyTorch class maps."""
    import onnxruntime as ort

    from ..legacy_models.inference import semantic_classes, semantic_tensor

    session = ort.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name
    agreement = []
    for item in images:
        if cancel is not None and cancel.is_set():
            raise UserError("已取消", "cancelled")
        reference = Path(item["prediction"])
        if not reference.is_file():
            continue
        rgb = cv2_rgb(item["path"])
        logits = session.run(None, {name: semantic_tensor(rgb, preprocessing)})[0][0]
        app = semantic_classes(logits, rgb.shape[1], rgb.shape[0])
        expected = cv2_labels(reference)
        agreement.append(float((app == expected).mean()))
    return agreement


def cv2_rgb(path: str | Path) -> np.ndarray:
    import cv2

    image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise UserError(f"无法读取图像：{Path(path).name}", "cv_invalid_image")
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def cv2_labels(path: Path) -> np.ndarray:
    import cv2

    labels = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if labels is None:
        raise UserError("无法读取预测标签图", "cv_invalid_mask")
    return labels if labels.ndim == 2 else labels[..., 0]


def _coverage_metrics(images: list[dict]) -> dict:
    """Foreground coverage (percent of pixels) against the truth: the phenotype a mask yields."""
    truth = {item["image_id"]: 100 * item["truth_coverage"] for item in images}
    predicted = {item["image_id"]: 100 * item["predicted_coverage"] for item in images}
    keys = list(truth)
    if not keys:
        return {"n": 0}
    observed = np.asarray([truth[key] for key in keys])
    estimate = np.asarray([predicted[key] for key in keys])
    error = estimate - observed
    variance = float(((observed - observed.mean()) ** 2).sum())
    return {"n": len(keys), "unit": "%", "mae": float(np.abs(error).mean()),
            "rmse": float(math.sqrt((error ** 2).mean())), "bias": float(error.mean()),
            "truth_mean": float(observed.mean()), "predicted_mean": float(estimate.mean()),
            "r2": float(1 - (error ** 2).sum() / variance) if variance > 0 else None}


def _evaluate_semantic(root: Path, params: dict, progress, cancel, snapshot: dict, split: dict) -> dict:
    candidate = params["candidate"]
    evaluation_id = params["evaluation_id"]
    directory = root / "runs" / candidate["training_run_id"] / "evaluations" / evaluation_id
    if directory.exists():
        shutil.rmtree(directory)
    progress(0.02, "导出测试集")
    data = cv_dataset.export_semantic(root, snapshot, split, directory / "data", ("test",))
    exported = json.loads(data.read_text("utf-8"))["subsets"]["test"]
    if not exported:
        raise UserError("测试集为空", "cv_empty_test")
    limit = params["max_prediction_images"]
    if candidate.get("family") == "dinov3":
        limit = max(1, limit)
    sample = exported[:limit]
    predictions = directory / "predictions"
    request = {"weights": str(root / candidate["weights_rel"]), "onnx": str(root / candidate["onnx_rel"]),
               "data": str(data), "device": params["runner_device"],
               "sample": [item["image_id"] for item in sample], "predictions_dir": str(predictions)}
    operation = "segformer_eval"
    if candidate.get("family") == "dinov3":
        from .dinov3_heads import resolve_candidate_base

        operation = "dinov3_semantic_eval"
        request["base_dir"] = str(resolve_candidate_base(candidate, cancel))
    result = runtime.run_operation(operation, request, directory / "logs", cancel=cancel,
                                   on_message=_relay(lambda value, message: progress(0.05 + 0.8 * value, message)))
    torch_metrics, onnx_metrics = result["torch"], result["onnx"]
    progress(0.88, "应用推理对拍")
    agreement = _app_semantic_agreement(
        root / candidate["onnx_rel"],
        [{"path": item["image"], "prediction": predictions / f"{item['image_id']}.png"} for item in sample],
        candidate["preprocessing"], cancel)
    images = result.get("images", [])
    onnx_delta = abs((torch_metrics.get("miou") or 0) - (onnx_metrics.get("miou") or 0))
    runner_agreement = [item["onnx_agreement"] for item in images]
    parity = {
        "onnx_miou_delta": onnx_delta,
        "runner_onnx_pixel_agreement": float(np.mean(runner_agreement)) if runner_agreement else None,
        "app_images": len(agreement),
        "app_pixel_agreement": float(np.mean(agreement)) if agreement else None,
        "app_pixel_agreement_min": float(min(agreement)) if agreement else None,
    }
    parity["passed"] = bool(agreement) and onnx_delta <= 0.02 and float(np.mean(agreement)) >= 0.99
    groups: dict[str, list[dict]] = {}
    for item in images:
        groups.setdefault(str(item.get("group")), []).append(item)
    failures = sorted(images, key=lambda item: item["iou"])[:20]
    report = {
        "id": evaluation_id, "candidate_id": candidate["id"], "split_id": params["split_id"],
        "split_sha256": params["split_sha256"], "test_images": len(exported),
        "test_groups": split["group_counts"].get("test"), "metrics": torch_metrics,
        "onnx_metrics": onnx_metrics, "per_class": result.get("per_class", {}),
        "coverage": _coverage_metrics(images), "parity": parity,
        "failures": [{"image_id": item["image_id"], "iou": round(item["iou"], 4),
                      "truth": round(100 * item["truth_coverage"], 2),
                      "predicted": round(100 * item["predicted_coverage"], 2)}
                     for item in failures if item["iou"] < 1],
        "created_at": now(),
    }
    if 1 < len(groups) <= 100:
        report["per_group"] = {key: _coverage_metrics(members) for key, members in groups.items()}
    report_path = directory / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    progress(0.98, "登记评估")
    return {"op": "evaluate", "evaluation": report | {"report_rel": report_path.relative_to(root).as_posix()},
            "files": [report_path.relative_to(root).as_posix()]}


def _evaluate(root: Path, params: dict, progress, cancel) -> dict:
    snapshot, split = _documents(root, params)
    candidate = params["candidate"]
    if candidate["task_type"] == "semantic_segmentation":
        return _evaluate_semantic(root, params, progress, cancel, snapshot, split)
    if candidate.get("family") == "dinov3":
        from .dinov3_heads import evaluate_classification

        return evaluate_classification(root, params, progress, cancel, snapshot, split)
    evaluation_id = params["evaluation_id"]
    yolo_task = cv_dataset.YOLO_TASK[candidate["task_type"]]
    directory = root / "runs" / candidate["training_run_id"] / "evaluations" / evaluation_id
    if directory.exists():
        shutil.rmtree(directory)
    data_dir = directory / "data"
    progress(0.02, "导出测试集")
    data = cv_dataset.export_yolo(root, snapshot, split, data_dir, ("test",))
    test_images = [image for image in snapshot["images"] if split["assignment"].get(image["id"]) == "test"]
    if not test_images:
        raise UserError("测试集为空", "cv_empty_test")
    limit = params["max_prediction_images"]
    files_for_runner = []
    for image in test_images if yolo_task == "classify" else test_images[:limit]:
        suffix = Path(image["blob"]).suffix
        if yolo_task == "classify":
            path = data_dir / "test" / cv_dataset._class_folder(image["label"], snapshot["classes"]) / f"{image['id']}{suffix}"
            item = {"label": image["label"]}
        else:
            path = data_dir / "images" / "test" / f"{image['id']}{suffix}"
            item = {}
        files_for_runner.append(item | {"image_id": image["id"], "path": str(path)})
    sample = files_for_runner[:limit]
    size = candidate["input_size"][0]
    request = {"task": yolo_task, "weights": str(root / candidate["weights_rel"]),
               "onnx": str(root / candidate["onnx_rel"]), "data": str(data), "imgsz": size,
               "conf": params["conf"], "iou": params["iou"], "device": params["runner_device"],
               "project": str(directory / "val"), "images": files_for_runner, "app_limit": len(sample)}
    result = runtime.run_operation("yolo_eval", request, directory / "logs", cancel=cancel,
                                   on_message=_relay(lambda value, message: progress(0.05 + 0.8 * value, message)))
    torch_metrics, onnx_metrics = result["torch"], result["onnx"]
    progress(0.88, "应用推理对拍")
    report: dict = {"id": evaluation_id, "candidate_id": candidate["id"], "split_id": params["split_id"],
                    "split_sha256": params["split_sha256"], "test_images": len(test_images),
                    "test_groups": split["group_counts"].get("test"), "metrics": torch_metrics,
                    "onnx_metrics": onnx_metrics, "per_class": result.get("per_class", {}),
                    "speed": result.get("speed", {}), "conf": params["conf"], "iou": params["iou"],
                    "created_at": now()}
    if yolo_task == "classify":
        labels = {image["id"]: image["label"] for image in test_images}
        app_top1 = _app_classification(root / candidate["onnx_rel"], sample, labels, size, cancel) if sample else None
        delta = abs(torch_metrics["top1"] - onnx_metrics["top1"])
        app_delta = abs(app_top1 - result["app_reference_top1"]) if app_top1 is not None else None
        report["parity"] = {"onnx_top1_delta": delta, "app_top1": app_top1, "app_images": len(sample),
                            "app_top1_delta": app_delta,
                            "passed": delta <= 0.02 and app_delta is not None and app_delta <= 0.02}
    else:
        truth = cv_dataset.gt_counts(snapshot, split, "test")
        predicted = {item["image_id"]: item["count"] for item in result.get("predictions", [])}
        report["counts"] = _count_metrics(truth, predicted)
        errors = sorted(((abs(predicted[key] - truth[key]), key) for key in predicted if key in truth), reverse=True)
        report["failures"] = [{"image_id": key, "truth": truth[key], "predicted": predicted[key]}
                              for error, key in errors[:20] if error > 0]
        delta_key = "mask_map50" if yolo_task == "segment" else "map50"
        delta = abs(torch_metrics[delta_key] - onnx_metrics[delta_key])
        parity = {f"onnx_{delta_key}_delta": delta}
        passed = delta <= 0.02
        if yolo_task == "detect":
            app = _app_detection_counts(root / candidate["onnx_rel"], sample, candidate["classes"], size,
                                        params["conf"], params["iou"], candidate.get("output_format"), cancel)
            differences = [abs(app[key] - predicted[key]) for key in app if key in predicted]
            parity.update(app_images=len(differences),
                          app_count_mae=float(np.mean(differences)) if differences else None,
                          app_count_max=int(max(differences)) if differences else None)
            passed = passed and bool(differences) and float(np.mean(differences)) <= 0.5
        else:
            parity["app_decoder"] = "not_applicable"
        parity["passed"] = passed
        report["parity"] = parity
        groups: dict[str, list[str]] = {}
        for image in test_images:
            groups.setdefault(str(image["groups"].get("group")), []).append(image["id"])
        if 1 < len(groups) <= 100:
            report["per_group"] = {key: _count_metrics({item: truth[item] for item in members},
                                                       predicted) for key, members in groups.items()}
    report_path = directory / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    progress(0.98, "登记评估")
    return {"op": "evaluate", "evaluation": report | {"report_rel": report_path.relative_to(root).as_posix()},
            "files": [report_path.relative_to(root).as_posix()]}


def _install_example(root: Path, params: dict, progress, cancel) -> dict:
    """Stage a bundled example as ordinary workshop records; publication commits them together."""
    import hashlib

    from .examples import ExampleManifest

    folder = Path(params["example_dir"])
    manifest = ExampleManifest.model_validate(json.loads((folder / "example.json").read_text("utf-8")))
    task = manifest.task
    job_id = params["_job_id"]
    stage = root / "cache" / job_id
    dataset_manifest, revision = cv_dataset.import_dataset(
        root, folder / manifest.dataset.path, task_type=task.task_type,
        data_format=manifest.dataset.format, classes=task.classes, group_by=manifest.dataset.group_by,
        group_pattern=manifest.dataset.group_pattern,
        progress=lambda value, message: progress(0.05 + 0.7 * value, message), cancel=cancel,
    )
    dataset_sha = cv_dataset.write_document(stage / "manifest.json", dataset_manifest)
    revision_sha = cv_dataset.write_document(stage / "r0001.json", revision)
    references = {"dataset_id": params["dataset_id"], "dataset_sha256": dataset_sha,
                  "annotation_set_id": params["annotation_set_id"], "annotation_revision": 1,
                  "annotation_sha256": revision_sha}
    snapshot = cv_dataset.snapshot_document(dataset_manifest, revision, references)
    snapshot_sha = cv_dataset.write_document(stage / "snapshot.json", snapshot)
    by_file = {image["file"]: image["id"] for image in dataset_manifest["images"]}
    recorded = json.loads((folder / manifest.split).read_text("utf-8"))
    if any(name not in by_file for name in recorded["assignment"]):
        raise UserError("示例划分引用了缺失的图像", "cv_example_invalid")
    split = cv_dataset.split_from_assignment(
        snapshot, {by_file[name]: subset for name, subset in recorded["assignment"].items()},
        strategy=recorded["strategy"], ratios=recorded["ratios"], seed=recorded["seed"],
        group_key=recorded.get("group_key", "group"))
    split_sha = cv_dataset.write_document(stage / "split.json", split | {"snapshot_sha256": snapshot_sha})
    progress(0.8, "登记示例结果")
    summary = cv_dataset.summarize(snapshot)
    staged = {
        f"cache/{job_id}/manifest.json": f"datasets/{params['dataset_id']}/manifest.json",
        f"cache/{job_id}/r0001.json": f"annotations/{params['annotation_set_id']}/r0001.json",
        f"cache/{job_id}/snapshot.json": f"snapshots/{params['snapshot_id']}.json",
        f"cache/{job_id}/split.json": f"splits/{params['split_id']}.json",
    }
    payload: dict = {
        "op": "install_example", "example": {"id": manifest.id, "version": manifest.version},
        "task": task.model_dump(mode="json") | {"source": manifest.source},
        # "dataset" is reserved by Job publication for GIS datasets.
        "example_dataset": {"name": manifest.dataset.name, "manifest_sha256": dataset_sha,
                    "format": dataset_manifest["format"], "classes": dataset_manifest["classes"],
                    "image_count": len(dataset_manifest["images"]), "source_splits": [],
                    "group_by": manifest.dataset.group_by, "group_pattern": manifest.dataset.group_pattern,
                    **{key: summary[key] for key in ("object_count", "class_counts", "group_count")}},
        "annotation": {"sha256": revision_sha, "object_count": summary["object_count"]},
        "snapshot": {"sha256": snapshot_sha, **references, **summary},
        "split": {"sha256": split_sha, "counts": split["counts"], "group_counts": split["group_counts"],
                  "strategy": split["strategy"], "ratios": split["ratios"], "seed": split["seed"],
                  "group_key": split["group_key"],
                  "assignment_sha256": hashlib.sha256(cv_dataset.canonical(split["assignment"])).hexdigest()},
        "files": [],
    }
    results = manifest.results
    run_rel = f"runs/{params['training_run_id']}"
    if results.candidate:
        source = folder / results.candidate
        candidate = json.loads((source / "candidate.json").read_text("utf-8"))
        target = stage / "candidate"
        target.mkdir(parents=True)
        shutil.copyfile(source / "model.onnx", target / "model.onnx")
        if cv_dataset.file_digest(target / "model.onnx") != candidate["onnx_sha256"]:
            raise UserError("示例模型校验值不匹配", "cv_example_invalid")
        if (source / "weights.pt").is_file():
            shutil.copyfile(source / "weights.pt", target / "weights.pt")
        candidate_id = params["candidate_id"]
        candidate |= {
            "id": candidate_id, "training_run_id": params["training_run_id"], "job_id": None,
            "split_id": params["split_id"], "snapshot_id": params["snapshot_id"],
            "dir_rel": f"candidates/{candidate_id}", "onnx_rel": f"candidates/{candidate_id}/model.onnx",
            "weights_rel": f"candidates/{candidate_id}/weights.pt", "example": manifest.id,
        }
        (target / "candidate.json").write_text(json.dumps(candidate, ensure_ascii=False, indent=2), "utf-8")
        staged[f"cache/{job_id}/candidate"] = f"candidates/{candidate_id}"
        payload["candidate"] = candidate
        payload["files"].append(f"candidates/{candidate_id}/model.onnx")
    run_stage = stage / "run"
    run_stage.mkdir()
    if results.training:
        source = folder / results.training
        for name, destination in (("metrics.jsonl", "metrics.jsonl"), ("results.csv", "train/results.csv")):
            if (source / name).is_file():
                (run_stage / destination).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, run_stage / destination)
    if results.evaluation and payload.get("candidate"):
        report = json.loads((folder / results.evaluation).read_text("utf-8"))
        report |= {"id": params["evaluation_id"], "candidate_id": params["candidate_id"],
                   "split_id": params["split_id"], "split_sha256": split_sha,
                   "failures": [dict(item, image_id=by_file.get(item["image_id"], item["image_id"]))
                                for item in report.get("failures", [])]}
        report_rel = f"{run_rel}/evaluations/{params['evaluation_id']}/report.json"
        path = run_stage / "evaluations" / params["evaluation_id"] / "report.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
        payload["evaluation"] = report | {"report_rel": report_rel}
    staged[f"cache/{job_id}/run"] = run_rel
    payload["staged"] = staged
    progress(0.95, "登记示例")
    return payload
