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
    sys.stdout.write(PREFIX + json.dumps({"type": kind, **payload}, ensure_ascii=False,
                                         default=str) + "\n")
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
    for name in ("ultralytics", "transformers", "onnx", "onnxruntime", "huggingface_hub"):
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


def yolo_train(request: dict) -> None:
    from ultralytics import YOLO

    resume = request.get("resume")
    model = YOLO(resume or request["base_weights"], task=request["task"])
    started = time.monotonic()

    def batch_end(trainer) -> None:
        if cancelled():
            emit("cancelled", epoch=int(trainer.epoch))
            sys.stdout.flush()
            os._exit(130)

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
    if task == "classify":
        return {"top1": float(result.top1), "top5": float(result.top5)}
    values = {
        "precision": float(result.box.mp), "recall": float(result.box.mr),
        "map50": float(result.box.map50), "map50_95": float(result.box.map),
    }
    if task == "segment":
        values.update({"mask_map50": float(result.seg.map50), "mask_map50_95": float(result.seg.map)})
    return values


def _per_class(result, task: str) -> dict:
    if task == "classify":
        return {}
    names = result.names
    return {names[int(index)]: float(value)
            for index, value in zip(result.box.ap_class_index, result.box.maps[result.box.ap_class_index])}


def yolo_eval(request: dict) -> None:
    from ultralytics import YOLO

    task, data = request["task"], request["data"]
    common = dict(data=data, split="test", imgsz=int(request["imgsz"]), batch=int(request.get("batch", 8)),
                  device=request.get("device", "cpu"), plots=False, verbose=False)
    if task != "classify":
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
    if task != "classify":
        conf = float(request.get("conf", 0.25))
        for index, item in enumerate(request.get("images", [])):
            if cancelled():
                emit("cancelled")
                os._exit(130)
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
         per_class=_per_class(torch_result, task), predictions=predictions,
         speed=numbers(getattr(torch_result, "speed", None)))


OPERATIONS = {"probe": probe, "yolo_train": yolo_train, "yolo_eval": yolo_eval}


def main() -> int:
    operation, path = sys.argv[1], Path(sys.argv[2])
    request = json.loads(path.read_text(encoding="utf-8"))
    try:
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
