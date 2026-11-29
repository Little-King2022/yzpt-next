"""Frozen-backbone operations loaded by the isolated cv-train entry point."""

from __future__ import annotations

import hashlib
import os
import random
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from dinov3_io import cached_array, class_logits, pixel_tensor
from runner import (
    _confusion,
    _epoch_metrics,
    _pick_preview_items,
    _publish_preview_manifest,
    _read_labels,
    _read_rgb,
    _torch_device,
    cancelled,
    emit,
    semantic_classes,
    semantic_metrics,
)
from transformers import DINOv3ViTModel


def stop_if_cancelled() -> None:
    if cancelled():
        raise KeyboardInterrupt


def backbone(path: str, device: torch.device) -> DINOv3ViTModel:
    model = DINOv3ViTModel.from_pretrained(path, local_files_only=True, attn_implementation="eager")
    return model.requires_grad_(False).eval().to(device)


def atomic_save(path: Path, write: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("wb") as stream:
            write(stream)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@torch.inference_mode()
def extract(request: dict) -> None:
    items, preprocessing = request["items"], request["preprocessing"]
    device = _torch_device(request["device"])
    dim = request["features"]
    patch_shape = ((preprocessing["size"] // 16) ** 2, dim)
    pending = [item for item in items if not cached_array(item["cls_path"], (dim,))
               or ("patch_path" in item and not cached_array(item["patch_path"], patch_shape))]
    written = 0
    if pending:
        model = backbone(request["base_dir"], device)
        first_patch = 1 + model.config.num_register_tokens
        batch = request["batch"]
        for offset in range(0, len(pending), batch):
            stop_if_cancelled()
            group = pending[offset:offset + batch]
            pixels = []
            for item in group:
                with Path(item["image"]).open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
                        raise ValueError("图像校验值不匹配")
                pixels.append(pixel_tensor(_read_rgb(item["image"]), preprocessing))
            tokens = model(torch.from_numpy(np.stack(pixels)).to(device)).last_hidden_state.float().cpu().numpy()
            if not np.isfinite(tokens).all():
                raise ValueError("DINOv3 特征包含无效数值")
            for item, values in zip(group, tokens, strict=True):
                if not cached_array(item["cls_path"], (dim,)):
                    atomic_save(Path(item["cls_path"]), lambda stream: np.save(stream, values[0]))
                if item.get("patch_path") and not cached_array(item["patch_path"], patch_shape):
                    atomic_save(Path(item["patch_path"]), lambda stream: np.save(stream, values[first_patch:]))
            written += len(group)
            emit("progress", value=written / len(pending), message="提取 DINOv3 特征")
    emit("result", extracted=written, cache_hits=len(items) - written)


def head_logits(head: torch.nn.Linear, features: torch.Tensor, size: int, semantic: bool) -> torch.Tensor:
    logits = head(features)
    if semantic:
        side = size // 16
        logits = logits.transpose(1, 2).reshape(-1, head.out_features, side, side)
        logits = F.interpolate(logits, size=(size, size), mode="bilinear", align_corners=False)
    return logits


class ExportedHead(torch.nn.Module):
    def __init__(self, encoder: DINOv3ViTModel, head: torch.nn.Linear, size: int, semantic: bool):
        super().__init__()
        self.encoder, self.head, self.size, self.semantic = encoder, head, size, semantic
        self.first_patch = 1 + encoder.config.num_register_tokens

    def forward(self, images: torch.Tensor) -> torch.Tensor:
        tokens = self.encoder(images).last_hidden_state
        features = tokens[:, self.first_patch:] if self.semantic else tokens[:, 0]
        return head_logits(self.head, features, self.size, self.semantic)


def from_checkpoint(checkpoint: dict, base_dir: str, device: torch.device) -> ExportedHead:
    encoder = backbone(base_dir, device)
    head = torch.nn.Linear(checkpoint["features"], len(checkpoint["labels"])).to(device)
    head.load_state_dict(checkpoint["head"])
    return ExportedHead(encoder, head, checkpoint["preprocessing"]["size"], checkpoint["semantic"]).eval()


def targets(items: list[dict], size: int, semantic: bool) -> np.ndarray:
    if not semantic:
        return np.asarray([item["label"] for item in items], dtype=np.int64)
    masks = [_read_labels(item["mask"], (item["height"], item["width"])) for item in items]
    return np.stack([cv2.resize(mask, (size, size), interpolation=cv2.INTER_NEAREST) for mask in masks])


def segmentation_weights(items: list[dict], size: int, classes: int) -> torch.Tensor:
    counts = np.zeros(classes, dtype=np.int64)
    for item in items:
        stop_if_cancelled()
        pixels = targets([item], size, True).reshape(-1)
        counts += np.bincount(pixels, minlength=classes)
    # Soften inverse-frequency weighting and cap its effect for very small classes.
    weights = np.sqrt(counts.max() / np.maximum(counts, 1)).clip(1, 8)
    return torch.tensor(weights, dtype=torch.float32)


def epoch(head: torch.nn.Linear, items: list[dict], state: dict, device: torch.device,
          loss_weights: torch.Tensor | None, optimizer: torch.optim.Optimizer | None = None) -> tuple[float, np.ndarray]:
    semantic, recipe, labels = state["semantic"], state["recipe"], state["labels"]
    size, batch = state["preprocessing"]["size"], recipe["batch"]
    key = "patch_path" if semantic else "cls_path"
    order = torch.randperm(len(items)).tolist() if optimizer else list(range(len(items)))
    confusion = np.zeros((len(labels), len(labels)), dtype=np.int64)
    loss_sum = 0.0
    with torch.set_grad_enabled(optimizer is not None):
        for offset in range(0, len(order), batch):
            stop_if_cancelled()
            sample = [items[index] for index in order[offset:offset + batch]]
            features = torch.from_numpy(np.stack([np.load(item[key], allow_pickle=False) for item in sample]))
            truth = targets(sample, size, semantic)
            target = torch.from_numpy(truth).long().to(device)
            logits = head_logits(head, features.to(device), size, semantic)
            loss = F.cross_entropy(logits, target, weight=loss_weights)
            if optimizer is not None:
                optimizer.zero_grad(set_to_none=True)
                loss.backward()
                optimizer.step()
            loss_sum += loss.item() * len(sample)
            confusion += _confusion(logits.detach().argmax(dim=1).cpu().numpy(), truth, len(labels))
    return loss_sum / len(order), confusion


def train(request: dict) -> None:
    started = time.monotonic()
    directory = Path(request["project"]) / "train" / "weights"
    last, best = directory / "last.pt", directory / "best.pt"
    state = (torch.load(last, map_location="cpu", weights_only=False) if request.get("resume")
             else request["state"])
    if state["base"] != request["base"]:
        raise ValueError("检查点的底座版本不一致")
    recipe, labels = state["recipe"], state["labels"]
    device = _torch_device(request["device"])
    random.seed(recipe["seed"])
    torch.manual_seed(recipe["seed"])
    head = torch.nn.Linear(state["features"], len(labels)).to(device)
    hyper = recipe["hyperparameters"]
    optimizer = torch.optim.AdamW(head.parameters(), lr=float(hyper.get("lr0", 0.001)),
                                  weight_decay=float(hyper.get("weight_decay", 0.01)))
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=recipe["epochs"])
    if request.get("resume"):
        head.load_state_dict(state["head"])
        optimizer.load_state_dict(state["optimizer"])
        scheduler.load_state_dict(state["scheduler"])
        torch.set_rng_state(state["torch_rng"])
        random.setstate(state["python_rng"])
        if device.type == "cuda" and state["cuda_rng"] is not None:
            torch.cuda.set_rng_state(state["cuda_rng"], device)
    best_score, best_epoch = state.get("best_score", -1.0), state.get("best_epoch", 0)
    completed = state.get("epoch", 0)
    splits = request["subsets"]
    loss_weights = None
    if state["semantic"]:
        if "loss_weights" not in state:
            state["loss_weights"] = segmentation_weights(splits["train"], state["preprocessing"]["size"], len(labels))
        loss_weights = state["loss_weights"].to(device)
    for number in range(completed + 1, recipe["epochs"] + 1):
        if completed - best_epoch >= recipe["patience"]:
            break
        train_loss, _ = epoch(head, splits["train"], state, device, loss_weights, optimizer)
        val_loss, confusion = epoch(head, splits["val"], state, device, loss_weights)
        if state["semantic"]:
            scores = semantic_metrics(confusion, labels)
            metrics = _epoch_metrics(train_loss, val_loss, scores, labels)
            score = scores["miou"]
        else:
            score = float(np.trace(confusion) / confusion.sum())
            metrics = {"train/loss": train_loss, "val/loss": val_loss, "metrics/accuracy_top1": score}
        scheduler.step()
        improved = score > best_score
        if improved:
            best_score, best_epoch = score, number
            state["best_head"] = {key: value.detach().cpu().clone() for key, value in head.state_dict().items()}
            state["best_metrics"] = metrics
            try:
                preview_dir = Path(request["project"]) / "previews"
                preview_dir.mkdir(parents=True, exist_ok=True)
                preview_samples = []
                key_name = "patch_path" if state["semantic"] else "cls_path"
                size_px = state["preprocessing"]["size"]
                with torch.no_grad():
                    for item in _pick_preview_items(splits["val"]):
                        feat = torch.from_numpy(np.load(item[key_name], allow_pickle=False)[None]).to(device)
                        out = head_logits(head, feat, size_px, state["semantic"])[0].float().cpu().numpy()
                        if state["semantic"]:
                            pred_map = semantic_classes(out, item["width"], item["height"])
                            truth_map = _read_labels(item["mask"], (item["height"], item["width"]))
                            ok, encoded = cv2.imencode(".png", pred_map)
                            if ok:
                                atomic_save(preview_dir / f"{item['image_id']}.png",
                                            lambda stream, b=encoded.tobytes(): stream.write(b))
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
                        else:
                            shifted = np.exp(out - np.max(out))
                            probs = shifted / max(float(shifted.sum()), 1e-12)
                            pred_idx = int(probs.argmax())
                            truth_idx = int(item["label"])
                            preview_samples.append({
                                "image_id": item["image_id"],
                                "truth_label": labels[truth_idx] if 0 <= truth_idx < len(labels) else None,
                                "predicted_label": labels[pred_idx] if 0 <= pred_idx < len(labels) else str(pred_idx),
                                "confidence": round(float(probs[pred_idx]), 4),
                            })
                if preview_samples:
                    _publish_preview_manifest(preview_dir, {
                        "schema": "yzpt.cv.previews/1", "epoch": number, "source": "live",
                        "task_type": "semantic_segmentation" if state["semantic"] else "image_classification",
                        "samples": preview_samples,
                    })
            except Exception:  # noqa: BLE001 - previews are best-effort UI evidence.
                pass
        state.update(epoch=number, head=head.state_dict(), optimizer=optimizer.state_dict(),
                     scheduler=scheduler.state_dict(), torch_rng=torch.get_rng_state(),
                     python_rng=random.getstate(), amp_enabled=False,
                     cuda_rng=torch.cuda.get_rng_state(device) if device.type == "cuda" else None,
                     best_score=best_score, best_epoch=best_epoch, metrics=metrics)
        # The best head and all mutable training state are published in one atomic write.
        atomic_save(last, lambda stream: torch.save(state, stream))
        completed = number
        emit("checkpoint", epoch=number, path=str(last))
        emit("metric", epoch=number, epochs=recipe["epochs"], metrics=metrics,
             elapsed_seconds=time.monotonic() - started)
        emit("progress", value=0.85 * number / recipe["epochs"], message="训练 DINOv3 头")
    stop_if_cancelled()
    selected = {key: state[key] for key in ("features", "labels", "semantic", "preprocessing", "base")}
    selected.update(head=state["best_head"], metrics=state["best_metrics"])
    atomic_save(best, lambda stream: torch.save(selected, stream))
    model = from_checkpoint(selected, request["base_dir"], torch.device("cpu"))
    size = state["preprocessing"]["size"]
    target = directory / "best.onnx"
    emit("progress", value=0.9, message="导出 DINOv3 ONNX")
    torch.onnx.export(model, torch.zeros((1, 3, size, size)), str(target), opset_version=17,
                      input_names=["images"], output_names=["logits"], dynamo=False, external_data=False)
    emit("result", onnx=str(target), best=str(best), metrics=selected["metrics"], labels=labels,
         epochs=recipe["epochs"], completed_epoch=completed, elapsed_seconds=time.monotonic() - started)


def evaluate_semantic(request: dict) -> None:
    from runner import segformer_eval

    device = _torch_device(request["device"])
    state = torch.load(request["weights"], map_location="cpu", weights_only=False)
    model = from_checkpoint(state, request["base_dir"], device)
    prep = state["preprocessing"]
    segformer_eval(request, prepared=(model, lambda image: pixel_tensor(image, prep)))


@torch.inference_mode()
def evaluate_classification(request: dict) -> None:
    import json

    import onnxruntime as ort

    device = _torch_device(request["device"])
    state = torch.load(request["weights"], map_location="cpu", weights_only=False)
    model = from_checkpoint(state, request["base_dir"], device)
    session = ort.InferenceSession(request["onnx"], providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name
    labels, prep = state["labels"], state["preprocessing"]
    results = []
    items = json.loads(Path(request["data"]).read_text("utf-8"))["items"]
    for index, item in enumerate(items):
        stop_if_cancelled()
        tensor = pixel_tensor(_read_rgb(item["image"]), prep)[None]
        eager = class_logits(model(torch.from_numpy(tensor).to(device)).cpu().numpy(), len(labels))
        exported = class_logits(session.run(None, {name: tensor})[0], len(labels))
        results.append({
            "image_id": item["image_id"], "group": item["group"], "truth": item["label"],
            "torch": int(eager.argmax()), "onnx": int(exported.argmax()),
            "torch_top5": bool(item["label"] in np.argsort(-eager, kind="stable")[:5]),
            "onnx_top5": bool(item["label"] in np.argsort(-exported, kind="stable")[:5]),
            "max_logit_delta": float(np.max(np.abs(eager - exported))),
        })
        emit("progress", value=(index + 1) / len(items), message="逐图评估")
    emit("result", images=results)


def run(operation: str, request: dict) -> None:
    torch.set_num_threads(min(torch.get_num_threads(), 4))
    OPERATIONS[operation](request)


OPERATIONS = {
    "dinov3_extract": extract, "dinov3_train": train,
    "dinov3_semantic_eval": evaluate_semantic, "dinov3_classification_eval": evaluate_classification,
}
