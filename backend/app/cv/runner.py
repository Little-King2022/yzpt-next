"""Training-runtime runner, executed by the separately installed cv-train interpreter (D-71).

This file is self-contained: it runs under ``python -I runner.py <op> <request.json>`` and must
not import the application package. Structured messages are single stdout lines prefixed with
``@@YZPT `` followed by JSON; everything else is library output kept in the log.

Cancellation is cooperative through the file named by ``YZPT_CANCEL_FILE``; the supervising Job
terminates the process tree if the runner does not stop in time.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import time
from pathlib import Path

PREFIX = "@@YZPT "


def emit(kind: str, **payload) -> None:
    # ASCII-escaped JSON survives any console code page; `-I` ignores PYTHONUTF8 on Windows.
    sys.stdout.write(PREFIX + json.dumps({"type": kind, **payload}, default=str) + "\n")
    sys.stdout.flush()


def cancelled() -> bool:
    marker = os.environ.get("YZPT_CANCEL_FILE")
    return bool(marker) and Path(marker).exists()


def numbers(values: dict | None) -> dict:
    result = {}
    for key, value in (values or {}).items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number == number and abs(number) != float("inf"):
            result[str(key)] = number
    return result


def probe(_request: dict) -> None:
    import torch

    info = {
        "python": platform.python_version(),
        "torch": torch.__version__,
        "cuda_available": bool(torch.cuda.is_available()),
        "cuda_version": torch.version.cuda,
        "mps_available": bool(getattr(torch.backends, "mps", None)
                              and torch.backends.mps.is_available()),
        "devices": [],
    }
    if info["cuda_available"]:
        for index in range(torch.cuda.device_count()):
            properties = torch.cuda.get_device_properties(index)
            info["devices"].append({"index": index, "name": properties.name,
                                    "memory_mb": int(properties.total_memory / 2**20)})
    for name in ("ultralytics", "transformers", "onnx", "onnxruntime", "huggingface_hub", "scipy"):
        try:
            module = __import__(name)
            info[name] = getattr(module, "__version__", "unknown")
        except ImportError:
            info[name] = None
    emit("result", **info)


def _metrics(trainer) -> dict:
    values = numbers(getattr(trainer, "metrics", None))
    loss = getattr(trainer, "tloss", None)
    try:
        # Ultralytics names its own loss vector; never guess the layout across versions.
        values.update(numbers(trainer.label_loss_items(loss, prefix="train")))
    except Exception:  # noqa: BLE001 - losses are optional evidence; validation metrics remain.
        pass
    return values


def _pick_preview_items(items: list, limit: int = 12) -> list:
    if len(items) <= limit:
        return list(items)
    indices = [round(i * (len(items) - 1) / (limit - 1)) for i in range(limit)]
    seen: list = []
    for idx in indices:
        if items[idx] not in seen:
            seen.append(items[idx])
    return seen


def _publish_preview_manifest(preview_dir: Path, payload: dict) -> None:
    preview_dir.mkdir(parents=True, exist_ok=True)
    temp = preview_dir / "manifest.json.tmp"
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, preview_dir / "manifest.json")


def _write_yolo_previews(run_dir: Path, epoch: int, task: str, weights: Path, data_arg: str,
                         imgsz: int, device: str) -> None:
    from ultralytics import YOLO

    if not weights.is_file():
        return
    data_path = Path(data_arg)
    preview_dir = run_dir / "previews"
    predictor = YOLO(str(weights), task=task)
    samples: list[dict] = []
    if task == "classify":
        val_dir = data_path / "val"
        if not val_dir.is_dir():
            return
        class_dirs = sorted(d for d in val_dir.iterdir() if d.is_dir())
        names = [d.name.split("_", 1)[-1] for d in class_dirs]
        files = [(img, idx) for idx, folder in enumerate(class_dirs) for img in sorted(folder.iterdir()) if img.is_file()]
        for img_path, truth_idx in _pick_preview_items(files):
            pred = predictor.predict(str(img_path), imgsz=imgsz, device=device, verbose=False)[0]
            pred_idx = int(pred.probs.top1)
            samples.append({
                "image_id": img_path.stem,
                "truth_label": names[truth_idx] if 0 <= truth_idx < len(names) else None,
                "predicted_label": names[pred_idx] if 0 <= pred_idx < len(names) else str(pred_idx),
                "confidence": round(float(pred.probs.top1conf), 4),
            })
        task_type = "image_classification"
    else:
        val_images_dir = data_path.parent / "images" / "val"
        if not val_images_dir.is_dir():
            return
        files = sorted(p for p in val_images_dir.iterdir() if p.is_file())
        for img_path in _pick_preview_items(files):
            pred = predictor.predict(str(img_path), imgsz=imgsz, conf=0.25, iou=0.7, device=device, verbose=False)[0]
            boxes = pred.boxes
            xyxy = boxes.xyxy.tolist() if boxes is not None else []
            box_xywh = [[round(float(x1), 2), round(float(y1), 2), round(float(x2 - x1), 2), round(float(y2 - y1), 2)]
                        for x1, y1, x2, y2 in xyxy]
            polygons = None
            if task == "segment" and getattr(pred, "masks", None) is not None:
                polygons = [
                    [[round(float(px), 2), round(float(py), 2)] for px, py in poly.tolist()] if len(poly) >= 3 else None
                    for poly in pred.masks.xy
                ]
            entry: dict = {
                "image_id": img_path.stem,
                "predicted_count": len(box_xywh),
                "boxes": box_xywh,
                "classes": [int(c) for c in boxes.cls.tolist()] if boxes is not None else [],
                "scores": [round(float(s), 4) for s in boxes.conf.tolist()] if boxes is not None else [],
            }
            if polygons is not None:
                entry["polygons"] = polygons
            samples.append(entry)
        task_type = "instance_segmentation" if task == "segment" else "object_detection"
    if samples:
        _publish_preview_manifest(preview_dir, {
            "schema": "yzpt.cv.previews/1", "epoch": epoch, "source": "live",
            "task_type": task_type, "samples": samples,
        })


def yolo_train(request: dict) -> None:
    from ultralytics import YOLO

    resume = request.get("resume")
    model = YOLO(resume or request["base_weights"], task=request["task"])
    started = time.monotonic()
    previewed_epochs: set[int] = set()

    def batch_end(trainer) -> None:
        if cancelled():
            emit("cancelled", epoch=int(trainer.epoch))
            sys.stdout.flush()
            os._exit(130)

    def model_saved(trainer) -> None:
        epochs = int(trainer.epochs)
        epoch = min(int(trainer.epoch) + 1, epochs)
        if epoch in previewed_epochs:
            return
        improved = epoch == 1 or getattr(trainer, "best_fitness", None) == getattr(trainer, "fitness", None)
        if not improved:
            return
        save_dir = Path(trainer.save_dir)
        weights = save_dir / "weights" / "best.pt"
        if not weights.is_file():
            weights = save_dir / "weights" / "last.pt"
        data_arg = str(request.get("data") or getattr(trainer.args, "data", ""))
        if not data_arg:
            return
        try:
            _write_yolo_previews(
                save_dir.parent, epoch, request["task"], weights, data_arg,
                int(request.get("imgsz") or getattr(trainer.args, "imgsz", 640)),
                str(request.get("device") or "cpu"),
            )
            previewed_epochs.add(epoch)
        except Exception:  # noqa: BLE001 - previews are best-effort UI evidence.
            pass

    def epoch_end(trainer) -> None:
        epochs = int(trainer.epochs)
        # Ultralytics re-validates the best weights once more after the last epoch.
        final = int(trainer.epoch) + 1 > epochs
        epoch = min(int(trainer.epoch) + 1, epochs)
        emit("metric", epoch=epoch, epochs=epochs, metrics=_metrics(trainer), final=final,
             elapsed_seconds=round(time.monotonic() - started, 1))
        emit("progress", value=min(0.9, 0.05 + 0.85 * epoch / max(epochs, 1)),
             message=f"训练 {epoch}/{epochs}")
        last = Path(trainer.save_dir) / "weights" / "last.pt"
        if last.exists():
            emit("checkpoint", path=str(last), epoch=epoch)

    model.add_callback("on_train_batch_end", batch_end)
    model.add_callback("on_model_save", model_saved)
    model.add_callback("on_fit_epoch_end", epoch_end)
    if resume:
        model.train(resume=True)
    else:
        model.train(
            data=request["data"], epochs=int(request["epochs"]), imgsz=int(request["imgsz"]),
            batch=request.get("batch", 16), device=request.get("device", "cpu"),
            seed=int(request.get("seed", 0)), deterministic=True,
            workers=int(request.get("workers", 2)), patience=int(request.get("patience", 50)),
            project=request["project"], name=request["name"], exist_ok=True,
            plots=False, verbose=False, val=True, amp=request.get("amp", True),
            **(request.get("hyperparameters") or {}),
        )
    trainer = model.trainer
    save_dir = Path(trainer.save_dir)
    best = save_dir / "weights" / "best.pt"
    last = save_dir / "weights" / "last.pt"
    if not best.exists():
        best = last
    emit("progress", value=0.92, message="导出 ONNX")
    exported = YOLO(str(best), task=request["task"]).export(
        format="onnx", imgsz=int(request["imgsz"]), opset=int(request.get("opset", 17)),
        dynamic=False, simplify=True, device="cpu",
    )
    emit("result", save_dir=str(save_dir), best=str(best), last=str(last),
         onnx=str(exported), metrics=_metrics(trainer), epochs=int(trainer.epochs),
         completed_epoch=int(trainer.epoch) + 1,
         elapsed_seconds=round(time.monotonic() - started, 1))


def _val_metrics(result, task: str) -> dict:
    values = {
        "precision": float(result.box.mp), "recall": float(result.box.mr),
        "map50": float(result.box.map50), "map50_95": float(result.box.map),
    }
    if task == "segment":
        values.update({"mask_map50": float(result.seg.map50), "mask_map50_95": float(result.seg.map)})
    return values


def _per_class(result) -> dict:
    names = result.names
    return {names[int(index)]: float(value)
            for index, value in zip(result.box.ap_class_index, result.box.maps[result.box.ap_class_index])}


def _classification_metrics(model, images: list[dict], *, size: int, device: str,
                            start: float, interval: float, message: str, limit: int = 0) -> tuple[dict, float | None]:
    top1 = top5 = sample_correct = 0
    for index, item in enumerate(images):
        if cancelled():
            raise KeyboardInterrupt
        prediction = model.predict(item["path"], imgsz=size, device=device, verbose=False)[0]
        matches = int(prediction.probs.top1 == item["label"])
        top1 += matches
        top5 += int(item["label"] in prediction.probs.top5)
        if index < limit:
            sample_correct += matches
        if index % 10 == 0 or index + 1 == len(images):
            emit("progress", value=start + interval * (index + 1) / len(images), message=message)
    return {"top1": top1 / len(images), "top5": top5 / len(images)}, sample_correct / limit if limit else None


def yolo_eval(request: dict) -> None:
    from ultralytics import YOLO

    task, data = request["task"], request["data"]
    if task == "classify":
        # Ultralytics' directory validator requires a train directory even for split=test.
        # Score the explicitly exported locked-test files without accessing any training images.
        images, size = request["images"], int(request["imgsz"])
        if not images:
            raise ValueError("分类测试集为空")
        torch_scores, app_reference = _classification_metrics(
            YOLO(request["weights"], task=task), images, size=size, device=request.get("device", "cpu"),
            start=0.1, interval=0.35, message="PyTorch 评估", limit=request.get("app_limit", 0),
        )
        onnx_scores, _ = _classification_metrics(
            YOLO(request["onnx"], task=task), images, size=size, device="cpu",
            start=0.45, interval=0.35, message="ONNX 评估",
        )
        emit("result", torch=torch_scores, onnx=onnx_scores, app_reference_top1=app_reference)
        return
    common = dict(data=data, split="test", imgsz=int(request["imgsz"]), batch=int(request.get("batch", 8)),
                  device=request.get("device", "cpu"), plots=False, verbose=False)
    common.update(conf=float(request.get("val_conf", 0.001)), iou=float(request.get("iou", 0.7)))
    emit("progress", value=0.1, message="PyTorch 评估")
    torch_model = YOLO(request["weights"], task=task)
    torch_result = torch_model.val(**common, project=request["project"], name="torch", exist_ok=True)
    emit("progress", value=0.45, message="ONNX 评估")
    onnx_model = YOLO(request["onnx"], task=task)
    onnx_common = common | {"device": "cpu", "batch": 1}
    onnx_result = onnx_model.val(**onnx_common, project=request["project"], name="onnx", exist_ok=True)
    emit("progress", value=0.75, message="逐图预测")
    predictions = []
    conf = float(request.get("conf", 0.25))
    for index, item in enumerate(request.get("images", [])):
        if cancelled():
            raise KeyboardInterrupt
        output = torch_model.predict(item["path"], imgsz=int(request["imgsz"]), conf=conf,
                                     iou=float(request.get("iou", 0.7)),
                                     device=request.get("device", "cpu"), verbose=False)[0]
        boxes = output.boxes
        predictions.append({
            "image_id": item["image_id"], "count": int(len(boxes)),
            "boxes": [[round(float(value), 2) for value in row] for row in boxes.xyxy.tolist()],
            "scores": [round(float(value), 4) for value in boxes.conf.tolist()],
            "classes": [int(value) for value in boxes.cls.tolist()],
        })
        emit("progress", value=0.75 + 0.2 * (index + 1) / max(len(request["images"]), 1),
             message="逐图预测")
    emit("result", torch=_val_metrics(torch_result, task), onnx=_val_metrics(onnx_result, task),
         per_class=_per_class(torch_result), predictions=predictions,
         speed=numbers(getattr(torch_result, "speed", None)))


def yolo_probe_eval(request: dict) -> None:
    from ultralytics import YOLO

    task = request["task"]
    result = YOLO(request["onnx"], task=task).val(
        data=request["data"], split="val", imgsz=request["imgsz"], device="cpu", batch=1,
        conf=0.001, plots=False, verbose=False, project=request["project"], exist_ok=True,
    )
    emit("result", metrics=_val_metrics(result, task))


# Semantic segmentation (SegFormer, transformers) ---------------------------------------------
#
# Canonical inference, shared with the application's ONNX decoder: RGB uint8 -> cv2 bilinear
# resize to S x S -> /255 -> ImageNet mean/std -> NCHW; the exported graph returns logits
# bilinearly upsampled to S x S; each class plane is resized back to the original size with cv2
# bilinear and the arg-max is the class (0 background, k + 1 for class k).

MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


def _torch_device(value) -> "object":
    import torch

    text = str(value if value is not None else "cpu")
    if text.isdigit():
        text = f"cuda:{text}"
    if text.startswith("cuda") and not torch.cuda.is_available():
        raise RuntimeError("训练运行时没有可用的 CUDA")
    return torch.device(text)


def _read_rgb(path: str):
    import cv2
    import numpy as np

    # np.fromfile + imdecode keeps non-ASCII Windows paths working.
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法读取图像：{Path(path).name}")
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def _read_labels(path: str, shape: tuple[int, int]):
    import cv2
    import numpy as np

    labels = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if labels is None:
        raise ValueError(f"无法读取标签图：{Path(path).name}")
    if labels.ndim == 3:
        labels = labels[..., 0]
    if labels.shape != shape:
        labels = cv2.resize(labels, (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST)
    return labels


def semantic_tensor(rgb, size: int):
    import cv2
    import numpy as np

    resized = cv2.resize(rgb, (size, size), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
    resized = (resized - np.asarray(MEAN, dtype=np.float32)) / np.asarray(STD, dtype=np.float32)
    return np.ascontiguousarray(resized.transpose(2, 0, 1))


def semantic_classes(logits, width: int, height: int):
    """(C, S, S) logits -> (H, W) uint8 classes at the original image size."""
    import cv2
    import numpy as np

    planes = [cv2.resize(np.asarray(plane, dtype=np.float32), (width, height), interpolation=cv2.INTER_LINEAR)
              for plane in logits]
    return np.argmax(np.stack(planes), axis=0).astype(np.uint8)


class SemanticSamples:
    """Map-style dataset (plain class so Windows DataLoader workers can pickle it)."""

    def __init__(self, items: list[dict], size: int, augment: dict | None, seed: int):
        self.items, self.size, self.augment, self.seed, self.epoch = items, size, augment, seed, 0

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, index: int):
        import cv2
        import numpy as np
        import torch

        item = self.items[index]
        rgb = _read_rgb(item["image"])
        labels = _read_labels(item["mask"], rgb.shape[:2])
        if self.augment:
            rng = np.random.default_rng([self.seed, self.epoch, index])
            if rng.random() < self.augment["fliplr"]:
                rgb, labels = rgb[:, ::-1], labels[:, ::-1]
            if rng.random() < self.augment["flipud"]:
                rgb, labels = rgb[::-1], labels[::-1]
            if self.augment["rot90"]:
                turns = int(rng.integers(0, 4))
                rgb, labels = np.rot90(rgb, turns), np.rot90(labels, turns)
            if self.augment["hsv_v"]:
                gain = 1 + rng.uniform(-self.augment["hsv_v"], self.augment["hsv_v"])
                rgb = np.clip(rgb.astype(np.float32) * gain, 0, 255).astype(np.uint8)
            rgb, labels = np.ascontiguousarray(rgb), np.ascontiguousarray(labels)
        image = semantic_tensor(rgb, self.size)
        target = cv2.resize(labels, (self.size, self.size), interpolation=cv2.INTER_NEAREST).astype(np.int64)
        return torch.from_numpy(image), torch.from_numpy(target)


class SegformerLogits:
    """Factory for the exported graph: SegFormer logits upsampled to the input size."""

    @staticmethod
    def wrap(model, size: int):
        import torch
        import torch.nn.functional as F

        class Exported(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.model = model

            def forward(self, images):
                logits = self.model(pixel_values=images).logits
                return F.interpolate(logits, size=(size, size), mode="bilinear", align_corners=False)

        return Exported()


def _segformer_from_checkpoint(checkpoint: dict):
    from transformers import SegformerConfig, SegformerForSemanticSegmentation

    model = SegformerForSemanticSegmentation(SegformerConfig.from_dict(checkpoint["config"]))
    model.load_state_dict(checkpoint["model"])
    return model


def _confusion(predicted, truth, classes: int):
    import numpy as np

    index = truth.astype(np.int64).reshape(-1) * classes + predicted.astype(np.int64).reshape(-1)
    valid = (truth.reshape(-1) < classes)
    return np.bincount(index[valid], minlength=classes * classes).reshape(classes, classes)


def semantic_metrics(confusion, labels: list[str]) -> dict:
    """mIoU over all classes, foreground IoU/Dice/precision/recall averaged over non-background classes."""
    import numpy as np

    confusion = np.asarray(confusion, dtype=np.float64)
    true_positive = np.diag(confusion)
    truth = confusion.sum(axis=1)
    predicted = confusion.sum(axis=0)
    union = truth + predicted - true_positive

    def ratio(top, bottom):
        return np.divide(top, bottom, out=np.full_like(top, np.nan), where=bottom > 0)

    iou = ratio(true_positive, union)
    dice = ratio(2 * true_positive, truth + predicted)
    precision = ratio(true_positive, predicted)
    recall = ratio(true_positive, truth)

    def mean(values):
        values = values[~np.isnan(values)]
        return float(values.mean()) if values.size else None

    return {
        "miou": mean(iou), "foreground_iou": mean(iou[1:]), "dice": mean(dice[1:]),
        "precision": mean(precision[1:]), "recall": mean(recall[1:]),
        "pixel_accuracy": float(true_positive.sum() / max(confusion.sum(), 1)),
        "per_class_iou": {labels[i]: (None if np.isnan(iou[i]) else float(iou[i])) for i in range(len(labels))},
    }


def _epoch_metrics(train_loss: float, val_loss: float, scores: dict, labels: list[str]) -> dict:
    values = {"train/loss": train_loss, "val/loss": val_loss, "metrics/mIoU": scores["miou"],
              "metrics/IoU(FG)": scores["foreground_iou"], "metrics/dice": scores["dice"],
              "metrics/pixel_accuracy": scores["pixel_accuracy"]}
    for name in labels[1:]:
        values[f"metrics/IoU({name})"] = scores["per_class_iou"].get(name)
    return numbers(values)


def segformer_train(request: dict) -> None:
    import random

    import numpy as np
    import torch
    import torch.nn.functional as F

    started = time.monotonic()
    resume_path = request.get("resume")
    checkpoint = None
    if resume_path:
        checkpoint = torch.load(resume_path, map_location="cpu", weights_only=False)
        original = dict(checkpoint["request"])
        original.update({key: request[key] for key in ("device", "workers") if key in request})
        request = original
    dataset = json.loads(Path(request["data"]).read_text("utf-8"))
    labels = dataset["labels"]
    size, epochs = int(request["imgsz"]), int(request["epochs"])
    seed = int(request.get("seed", 0))
    options = {"lr0": 6e-5, "lrf": 0.01, "weight_decay": 0.01, "warmup_epochs": 1.0, "dice": 0.5,
               "fliplr": 0.5, "flipud": 0.5, "rot90": True, "hsv_v": 0.2, "amp": True}
    options.update(request.get("hyperparameters") or {})
    device = _torch_device(request.get("device", "cpu"))
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)

    if checkpoint is not None:
        model = _segformer_from_checkpoint(checkpoint)
    else:
        from transformers import SegformerForSemanticSegmentation

        model = SegformerForSemanticSegmentation.from_pretrained(
            request["base_dir"], num_labels=len(labels),
            id2label={index: name for index, name in enumerate(labels)},
            label2id={name: index for index, name in enumerate(labels)},
            ignore_mismatched_sizes=True, local_files_only=True,
        )
    model.to(device)
    augment = {key: options[key] for key in ("fliplr", "flipud", "rot90", "hsv_v")}
    train_set = SemanticSamples(dataset["subsets"]["train"], size, augment, seed)
    val_set = SemanticSamples(dataset["subsets"]["val"], size, None, seed)
    workers = int(request.get("workers", 2))
    batch = int(request.get("batch", 8))
    generator = torch.Generator()
    generator.manual_seed(seed)
    train_loader = torch.utils.data.DataLoader(
        train_set, batch_size=batch, shuffle=True, num_workers=workers, drop_last=len(train_set) > batch,
        pin_memory=device.type == "cuda", generator=generator)
    val_loader = torch.utils.data.DataLoader(
        val_set, batch_size=batch, shuffle=False, num_workers=workers, pin_memory=device.type == "cuda")
    head = [parameter for name, parameter in model.named_parameters() if name.startswith("decode_head")]
    backbone = [parameter for name, parameter in model.named_parameters() if not name.startswith("decode_head")]
    lr0 = float(options["lr0"])
    optimizer = torch.optim.AdamW([{"params": backbone, "lr": lr0}, {"params": head, "lr": lr0 * 10}],
                                  lr=lr0, weight_decay=float(options["weight_decay"]))
    steps = max(1, epochs * len(train_loader))
    warmup = int(float(options["warmup_epochs"]) * len(train_loader))
    floor = float(options["lrf"])

    def schedule(step: int) -> float:
        if warmup and step < warmup:
            return max(1e-3, (step + 1) / warmup)
        progress = min(1.0, (step - warmup) / max(1, steps - warmup))
        return floor + (1 - floor) * (1 - progress) ** 1.0

    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, schedule)
    use_amp = bool(options["amp"]) and device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)
    start_epoch, best_score, stale, best_metrics = 0, -1.0, 0, {}
    if checkpoint is not None:
        optimizer.load_state_dict(checkpoint["optimizer"])
        scheduler.load_state_dict(checkpoint["scheduler"])
        scaler.load_state_dict(checkpoint["scaler"])
        start_epoch = int(checkpoint["epoch"])
        best_score, stale = float(checkpoint["best_score"]), int(checkpoint["stale"])
        best_metrics = checkpoint.get("best_metrics", {})
        torch.set_rng_state(checkpoint["rng"]["torch"])
        np.random.set_state(checkpoint["rng"]["numpy"])
        random.setstate(checkpoint["rng"]["python"])
        generator.set_state(checkpoint["rng"]["loader"])
        if torch.cuda.is_available() and checkpoint["rng"].get("cuda") is not None:
            torch.cuda.set_rng_state_all(checkpoint["rng"]["cuda"])
    save_dir = Path(request["project"]) / request.get("name", "train")
    weights = save_dir / "weights"
    weights.mkdir(parents=True, exist_ok=True)
    last, best = weights / "last.pt", weights / "best.pt"
    patience = int(request.get("patience", 50))
    dice_weight = float(options["dice"])

    def loss_of(logits, target):
        logits = F.interpolate(logits, size=target.shape[-2:], mode="bilinear", align_corners=False)
        loss = F.cross_entropy(logits, target)
        if dice_weight > 0:
            probabilities = logits.float().softmax(dim=1)[:, 1:]
            one_hot = F.one_hot(target, num_classes=len(labels)).permute(0, 3, 1, 2).float()[:, 1:]
            overlap = (probabilities * one_hot).sum(dim=(0, 2, 3))
            total = probabilities.sum(dim=(0, 2, 3)) + one_hot.sum(dim=(0, 2, 3))
            loss = loss + dice_weight * (1 - ((2 * overlap + 1) / (total + 1)).mean())
        return loss, logits

    completed = start_epoch
    for epoch in range(start_epoch, epochs):
        completed = epoch + 1
        train_set.epoch = epoch
        model.train()
        total, count = 0.0, 0
        for images, target in train_loader:
            if cancelled():
                emit("cancelled", epoch=epoch)
                sys.stdout.flush()
                os._exit(130)
            images, target = images.to(device, non_blocking=True), target.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=use_amp):
                loss, _logits = loss_of(model(pixel_values=images).logits, target)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()
            scheduler.step()
            total += float(loss.detach()) * images.shape[0]
            count += images.shape[0]
        model.eval()
        confusion = np.zeros((len(labels), len(labels)), dtype=np.int64)
        val_total, val_count = 0.0, 0
        with torch.no_grad():
            for images, target in val_loader:
                if cancelled():
                    emit("cancelled", epoch=epoch)
                    sys.stdout.flush()
                    os._exit(130)
                images, target = images.to(device), target.to(device)
                with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=use_amp):
                    loss, logits = loss_of(model(pixel_values=images).logits, target)
                val_total += float(loss) * images.shape[0]
                val_count += images.shape[0]
                confusion += _confusion(logits.argmax(dim=1).cpu().numpy(), target.cpu().numpy(), len(labels))
        scores = semantic_metrics(confusion, labels)
        values = _epoch_metrics(total / max(count, 1), val_total / max(val_count, 1), scores, labels)
        score = scores["miou"] or 0.0
        improved = score > best_score
        if improved:
            best_score, stale, best_metrics = score, 0, values
            torch.save({"model": model.state_dict(), "config": model.config.to_dict(), "labels": labels,
                        "imgsz": size, "epoch": epoch + 1, "metrics": values}, best)
            try:
                import cv2

                preview_dir = Path(request["project"]) / "previews"
                preview_dir.mkdir(parents=True, exist_ok=True)
                preview_samples = []
                with torch.no_grad():
                    for item in _pick_preview_items(dataset["subsets"]["val"]):
                        rgb = _read_rgb(item["image"])
                        truth_map = _read_labels(item["mask"], rgb.shape[:2])
                        inp = torch.from_numpy(semantic_tensor(rgb, size))[None].to(device)
                        with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=use_amp):
                            out = F.interpolate(model(pixel_values=inp).logits, size=(size, size),
                                                mode="bilinear", align_corners=False)[0].float().cpu().numpy()
                        pred_map = semantic_classes(out, rgb.shape[1], rgb.shape[0])
                        ok, encoded = cv2.imencode(".png", pred_map)
                        if ok:
                            tmp_png = preview_dir / f"{item['image_id']}.png.tmp"
                            tmp_png.write_bytes(encoded.tobytes())
                            os.replace(tmp_png, preview_dir / f"{item['image_id']}.png")
                        fg_pred, fg_truth = pred_map > 0, truth_map > 0
                        union = int((fg_pred | fg_truth).sum())
                        iou_val = 1.0 if union == 0 else int((fg_pred & fg_truth).sum()) / union
                        total_px = max(1, truth_map.size)
                        preview_samples.append({
                            "image_id": item["image_id"],
                            "iou": round(float(iou_val), 4),
                            "truth_coverage": round(100.0 * float(fg_truth.sum()) / total_px, 2),
                            "predicted_coverage": round(100.0 * float(fg_pred.sum()) / total_px, 2),
                        })
                if preview_samples:
                    _publish_preview_manifest(preview_dir, {
                        "schema": "yzpt.cv.previews/1", "epoch": epoch + 1, "source": "live",
                        "task_type": "semantic_segmentation", "samples": preview_samples,
                    })
            except Exception:  # noqa: BLE001 - previews are best-effort UI evidence.
                pass
        else:
            stale += 1
        torch.save({
            "model": model.state_dict(), "config": model.config.to_dict(), "labels": labels, "imgsz": size,
            "optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict(),
            "scaler": scaler.state_dict(), "epoch": epoch + 1, "best_score": best_score, "stale": stale,
            "best_metrics": best_metrics, "request": {key: value for key, value in request.items() if key != "resume"},
            "rng": {"torch": torch.get_rng_state(), "numpy": np.random.get_state(), "python": random.getstate(),
                    "loader": generator.get_state(),
                    "cuda": torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None},
        }, last)
        emit("metric", epoch=epoch + 1, epochs=epochs, metrics=values, final=False,
             elapsed_seconds=round(time.monotonic() - started, 1))
        emit("progress", value=min(0.9, 0.05 + 0.85 * (epoch + 1) / max(epochs, 1)),
             message=f"训练 {epoch + 1}/{epochs}")
        emit("checkpoint", path=str(last), epoch=epoch + 1)
        if stale >= patience:
            break
    if not best.exists():
        raise RuntimeError("训练没有产出可用权重")
    emit("progress", value=0.92, message="导出 ONNX")
    onnx_path = save_dir / "weights" / "best.onnx"
    export_segformer(best, onnx_path)
    emit("metric", epoch=completed, epochs=epochs, metrics=best_metrics, final=True,
         elapsed_seconds=round(time.monotonic() - started, 1))
    emit("result", save_dir=str(save_dir), best=str(best), last=str(last), onnx=str(onnx_path),
         metrics=best_metrics, epochs=epochs, completed_epoch=completed, labels=labels,
         elapsed_seconds=round(time.monotonic() - started, 1))


def export_segformer(weights: Path, target: Path) -> None:
    import onnx
    import torch

    checkpoint = torch.load(weights, map_location="cpu", weights_only=False)
    size = int(checkpoint["imgsz"])
    model = SegformerLogits.wrap(_segformer_from_checkpoint(checkpoint).eval(), size).eval()
    dummy = torch.zeros(1, 3, size, size)
    temporary = target.with_suffix(".tmp.onnx")
    torch.onnx.export(model, (dummy,), str(temporary), input_names=["images"], output_names=["logits"],
                      opset_version=17, dynamo=False, do_constant_folding=True)
    graph = onnx.load(str(temporary))
    for key, value in {"task": "semantic_segmentation", "labels": json.dumps(checkpoint["labels"], ensure_ascii=False),
                       "imgsz": str(size), "mean": json.dumps(MEAN), "std": json.dumps(STD)}.items():
        entry = graph.metadata_props.add()
        entry.key, entry.value = key, value
    onnx.save(graph, str(target))
    temporary.unlink(missing_ok=True)


def segformer_eval(request: dict, *, prepared: tuple | None = None) -> None:
    """Score the locked test subset with PyTorch and ONNX Runtime through the canonical decoder."""
    import cv2
    import numpy as np
    import onnxruntime as ort
    import torch

    dataset = json.loads(Path(request["data"]).read_text("utf-8"))
    items = dataset["subsets"]["test"]
    labels = dataset["labels"]
    device = _torch_device(request.get("device", "cpu"))
    if prepared is None:
        checkpoint = torch.load(request["weights"], map_location="cpu", weights_only=False)
        size = int(checkpoint["imgsz"])
        model = SegformerLogits.wrap(_segformer_from_checkpoint(checkpoint).eval(), size).to(device).eval()

        def preprocess(image):
            return semantic_tensor(image, size)
    else:
        model, preprocess = prepared
    session = ort.InferenceSession(request["onnx"], providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name
    sample = set(request.get("sample", []))
    predictions = Path(request["predictions_dir"])
    predictions.mkdir(parents=True, exist_ok=True)
    torch_confusion = np.zeros((len(labels), len(labels)), dtype=np.int64)
    onnx_confusion = np.zeros_like(torch_confusion)
    per_image = []
    for index, item in enumerate(items):
        if cancelled():
            emit("cancelled")
            os._exit(130)
        rgb = _read_rgb(item["image"])
        height, width = rgb.shape[:2]
        truth = _read_labels(item["mask"], (height, width))
        tensor = preprocess(rgb)
        with torch.no_grad():
            logits = model(torch.from_numpy(tensor)[None].to(device))[0].float().cpu().numpy()
        predicted = semantic_classes(logits, width, height)
        onnx_predicted = semantic_classes(session.run(None, {name: tensor[None]})[0][0], width, height)
        torch_confusion += _confusion(predicted, truth, len(labels))
        onnx_confusion += _confusion(onnx_predicted, truth, len(labels))
        foreground, truth_foreground = predicted > 0, truth > 0
        union = int((foreground | truth_foreground).sum())
        per_image.append({
            "image_id": item["image_id"], "group": item.get("group"),
            "iou": float((foreground & truth_foreground).sum() / union) if union else 1.0,
            "truth_coverage": float(truth_foreground.mean()), "predicted_coverage": float(foreground.mean()),
            "onnx_agreement": float((predicted == onnx_predicted).mean()),
        })
        if item["image_id"] in sample:
            ok, encoded = cv2.imencode(".png", predicted)
            if ok:
                encoded.tofile(str(predictions / f"{item['image_id']}.png"))
        emit("progress", value=0.05 + 0.9 * (index + 1) / max(len(items), 1), message="逐图评估")
    torch_scores = semantic_metrics(torch_confusion, labels)
    onnx_scores = semantic_metrics(onnx_confusion, labels)
    emit("result", torch={key: value for key, value in torch_scores.items() if key != "per_class_iou"},
         onnx={key: value for key, value in onnx_scores.items() if key != "per_class_iou"},
         per_class=torch_scores["per_class_iou"], images=per_image)


def hf_parquet(request: dict) -> None:
    """Extract local, verified Parquet rows without sending image bytes through JSONL."""
    from io import BytesIO

    import polars as pl
    from PIL import Image

    directory = Path(request["directory"])
    annotation = request["annotation"]
    allowed = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "BMP": ".bmp", "TIFF": ".tif"}

    def save(raw: dict, stem: str) -> str:
        payload = raw.get("bytes") if isinstance(raw, dict) else None
        if not payload:
            raise ValueError("图像列必须内嵌图像字节")
        with Image.open(BytesIO(payload)) as image:
            suffix = allowed.get(image.format)
        if not suffix:
            raise ValueError("不支持 Parquet 中的图像编码")
        name = stem + suffix
        (directory / name).write_bytes(payload)
        return name

    table = pl.scan_parquet(request["path"]).select(["image", annotation]).head(request["limit"])
    count = 0
    with (directory / "rows.jsonl").open("w", encoding="utf-8") as stream:
        for batch in table.collect_batches(chunk_size=64):
            for row in batch.iter_rows(named=True):
                if cancelled():
                    raise KeyboardInterrupt
                name = save(row["image"], f"image-{count:06d}")
                value = save(row[annotation], f"mask-{count:06d}") if request["mask"] else row[annotation]
                stream.write(json.dumps({"image": name, "annotation": value}, allow_nan=False) + "\n")
                count += 1
            emit("progress", message=f"解码分片 {count} 张")
    emit("result", rows=count)


def sam3_annotation(request: dict) -> None:
    import runpy

    run = runpy.run_path(str(Path(__file__).with_name("sam3_runner.py")))["run"]
    run(request, emit, cancelled)


def leaf_study_extract(request: dict) -> None:
    import runpy

    run = runpy.run_path(str(Path(__file__).with_name("leaf_study_runner.py")))["run"]
    run(request, emit, cancelled)


def image_study_extract(request: dict) -> None:
    import runpy

    run = runpy.run_path(str(Path(__file__).with_name("image_study_runner.py")))["run"]
    run(request, emit, cancelled)


OPERATIONS = {"probe": probe, "yolo_train": yolo_train, "yolo_eval": yolo_eval,
              "segformer_train": segformer_train, "segformer_eval": segformer_eval,
              "hf_parquet": hf_parquet, "yolo_probe_eval": yolo_probe_eval,
              "sam3_annotation": sam3_annotation, "image_study_extract": image_study_extract,
              "leaf_study_extract": leaf_study_extract}


def main() -> int:
    operation, path = sys.argv[1], Path(sys.argv[2])
    request = json.loads(path.read_text(encoding="utf-8"))
    try:
        if operation.startswith("dinov3_"):
            # Isolated mode removes the script directory from sys.path.
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            sys.modules["runner"] = sys.modules[__name__]
            from dinov3_runner import run as run_dinov3

            run_dinov3(operation, request)
        else:
            OPERATIONS[operation](request)
    except KeyboardInterrupt:
        emit("cancelled")
        return 130
    except Exception as error:  # Reported to the supervising Job; the traceback stays in stderr.
        import traceback

        traceback.print_exc()
        emit("error", code=type(error).__name__, message=str(error)[:2000])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
