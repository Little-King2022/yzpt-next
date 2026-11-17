"""Export trusted legacy weights in a separately prepared, exactly pinned CPU environment.

This developer tool never creates environments or installs dependencies. The product does not
import it. Source weights are copied before invoking exporters and remain read-only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", dest="source", type=Path, required=True,
                        help="Read-only redbox directory containing models/")
    parser.add_argument("--output-root", dest="output", type=Path, required=True,
                        help="Destination model-library directory")
    parser.add_argument("--actual-parity-image", dest="image", type=Path, required=True,
                        help="Actual RGB crop used for Torch/ORT numerical parity")
    parser.add_argument("--working-root", dest="working", type=Path,
                        help="Separate staging directory; defaults to a new native temporary directory")
    parser.add_argument("--check-environment", action="store_true",
                        help="Validate pinned dependencies and isolation, then exit before loading models")
    args = parser.parse_args()
    args.source, args.output, args.image = args.source.resolve(), args.output.resolve(), args.image.resolve()
    args.working = args.working.resolve() if args.working else Path(tempfile.mkdtemp(prefix="yzpt-model-export-"))
    if args.output.is_relative_to(args.source) or args.working.is_relative_to(args.source):
        raise SystemExit("Output and staging directories must be outside the read-only source root")
    if not (args.source / "models").is_dir() or not args.image.is_file():
        raise SystemExit("Source models directory or actual parity image does not exist")
    args.working.mkdir(parents=True, exist_ok=True)
    # Set these before importing any third-party code, including Ultralytics.
    os.environ["YOLO_AUTOINSTALL"] = "false"
    os.environ["YOLO_CONFIG_DIR"] = str(args.working / "ultralytics-settings")
    os.environ["VIRTUAL_ENV"] = sys.prefix
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
    if sys.version_info[:2] != (3, 11):
        raise SystemExit("The validated export environment requires Python 3.11")
    requirements = Path(__file__).with_name("legacy-model-export-requirements.txt")
    if not requirements.is_file():
        raise SystemExit("The exact export requirements file is missing")
    mismatches = []
    for line in requirements.read_text("utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        package, expected = line.strip().split("==", 1)
        try:
            installed = version(package)
        except PackageNotFoundError:
            installed = "missing"
        if installed != expected:
            mismatches.append(f"{package}: expected {expected}, got {installed}")
    if mismatches:
        raise SystemExit("Export dependency versions do not match:\n" + "\n".join(mismatches))
    if args.check_environment:
        print(json.dumps({"python": sys.version.split()[0], "executable": sys.executable,
                          "requirements": str(requirements), "versions_match": True,
                          "automatic_dependency_install": False,
                          "isolated_config": os.environ["YOLO_CONFIG_DIR"]}))
        return
    import cv2
    import numpy as np
    import onnx
    import onnxruntime as ort
    import torch
    import torchvision
    from PIL import Image
    from torch import nn
    from torch.nn import functional
    from ultralytics import YOLO
    from ultralytics import __version__ as ultralytics_version

    image = Image.open(args.image).convert("RGB")
    versions = {"torch": torch.__version__, "torchvision": torchvision.__version__,
                "ultralytics": ultralytics_version, "onnxruntime": ort.__version__,
                "numpy": np.__version__, "onnx": onnx.__version__}
    torch.set_num_threads(2)
    specifications = [
        ("fennie.pt", "tiller-yolo-detect-v1", "茎蘖目标检测 V1.0", "tiller_detection", 640),
        ("binghai.pt", "disease-yolo-detect-v1", "病害目标检测 V1.0", "disease_detection", 640),
        ("haichong.pt", "insect-yolo-detect-v1", "虫害目标检测 V1.0", "insect_detection", 640),
        ("cls3-best.pt", "phenology-yolo-cls-v1", "物候期三分类 V1.0", "phenology_classification", 224),
    ]
    summary = []

    def first_tensor(value):
        while isinstance(value, (tuple, list)):
            value = value[0]
        return value

    def parity(model, exported: Path, tensor: np.ndarray) -> dict:
        with torch.no_grad():
            reference = first_tensor(model(torch.from_numpy(tensor))).detach().cpu().numpy()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        session = ort.InferenceSession(str(exported), sess_options=options, providers=["CPUExecutionProvider"])
        actual = session.run(None, {session.get_inputs()[0].name: tensor})[0]
        if reference.shape != actual.shape:
            raise RuntimeError(f"Shape mismatch: {reference.shape}, {actual.shape}")
        absolute = np.abs(reference - actual)
        result = {"input_image": str(args.image.resolve()), "input_image_sha256": sha256(args.image),
                  "shape": list(actual.shape), "max_absolute_error": float(absolute.max()),
                  "mean_absolute_error": float(absolute.mean()), "finite": bool(np.isfinite(actual).all()),
                  "np_allclose_rtol_1e-3_atol_1e-3": bool(np.allclose(reference, actual, rtol=1e-3, atol=1e-3))}
        if not result["finite"] or not result["np_allclose_rtol_1e-3_atol_1e-3"]:
            raise RuntimeError("ONNX numerical parity failed: " + json.dumps(result))
        return result

    def publish(identifier, name, task, source_path, exported, classes, preprocessing, check,
                original_classes=None):
        destination = args.output / identifier
        destination.mkdir(parents=True, exist_ok=True)
        weights = destination / "model.onnx"
        shutil.copyfile(exported, weights)
        manifest = {"id": identifier, "name": name, "version": "1.0", "task": task,
            "architecture": "resnet50-fc" if identifier.startswith("growth-") else "ultralytics-yolo",
            "file": weights.name, "sha256": sha256(weights), "size_bytes": weights.stat().st_size,
            "source": "旧版 YZPT redbox/" + source_path.name + "，独立原生环境转换；训练作物与视角适用性不明，农业精度未验证",
            "input_size": [preprocessing["size"], preprocessing["size"]], "classes": classes,
            "confidence": 0.25, "iou": 0.5, "preprocessing": preprocessing,
            "provenance": {"source_weight_name": source_path.name, "source_weight_sha256": sha256(source_path),
                "export_versions": versions, "opset": 17, "device": "cpu", "parity": check,
                "original_class_names": original_classes, "agricultural_accuracy": "unverified",
                "training_crop_and_viewpoint_applicability": "unknown"}}
        (destination / "model.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary.append(manifest)
        (args.working / "export-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"id": identifier, "sha256": manifest["sha256"], "parity": check}, ensure_ascii=False), flush=True)

    for filename, identifier, name, task, size in specifications:
        directory = "dabao2" if filename == "cls3-best.pt" else "suken"
        source_path = args.source / "models" / directory / filename
        copied = args.working / filename
        shutil.copyfile(source_path, copied)
        yolo = YOLO(str(copied))
        model = yolo.model.eval().cpu().float()
        original_classes = {str(key): str(value) for key, value in model.names.items()}
        classes = [str(model.names[key]) for key in sorted(model.names)]
        if task == "phenology_classification":
            classes = ["开花期", "灌浆期", "成熟期"]
            preprocessing = {"type": "resize_shorter_center_crop", "size": size,
                             "mean": [0, 0, 0], "std": [1, 1, 1], "output": "probabilities"}
            transform = torchvision.transforms.Compose([
                torchvision.transforms.Resize(size), torchvision.transforms.CenterCrop(size),
                torchvision.transforms.ToTensor()])
            tensor = transform(image).unsqueeze(0).numpy()
        else:
            preprocessing = {"type": "letterbox", "size": size, "rgb_scale": "uint8 / 255",
                             "padding": 114, "output": "xywh_class_scores"}
            rgb = np.asarray(image)
            height, width = rgb.shape[:2]
            ratio = min(size / width, size / height)
            rw, rh = round(width * ratio), round(height * ratio)
            dx, dy = (size - rw) // 2, (size - rh) // 2
            padded = np.full((size, size, 3), 114, dtype=np.uint8)
            padded[dy:dy + rh, dx:dx + rw] = cv2.resize(rgb, (rw, rh))
            tensor = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], dtype=np.float32) / 255
        with torch.no_grad():
            exported = Path(yolo.export(format="onnx", imgsz=size, opset=17, simplify=False,
                                        dynamic=False, device="cpu", batch=1))
        model.eval()
        check = parity(model, exported, tensor)
        publish(identifier, name, task, source_path, exported, classes, preprocessing, check, original_classes)
        del yolo, model

    class GrowthModel(nn.Module):
        def __init__(self):
            super().__init__()
            resnet = torchvision.models.resnet50(weights=None)
            self.resnet = nn.Sequential(*list(resnet.children())[:-1])
            self.fc1, self.bn1 = nn.Linear(2048, 1024), nn.BatchNorm1d(1024, momentum=0.01)
            self.fc2, self.bn2 = nn.Linear(1024, 768), nn.BatchNorm1d(768, momentum=0.01)
            self.fc3, self.drop_p = nn.Linear(768, 8), 0.3

        def forward(self, value):
            value = self.resnet(value).view(value.size(0), -1)
            value = functional.relu(self.bn1(self.fc1(value)))
            value = functional.relu(self.bn2(self.fc2(value)))
            value = functional.dropout(value, p=self.drop_p, training=self.training)
            return self.fc3(value)

    source_path = args.source / "models" / "suken" / "pheno.pth"
    copied = args.working / "pheno.pth"
    shutil.copyfile(source_path, copied)
    state = torch.load(copied, map_location="cpu", weights_only=True)
    state = {key.removeprefix("module."): value for key, value in state.items()}
    model = GrowthModel().eval()
    model.load_state_dict(state)
    transform = torchvision.transforms.Compose([
        torchvision.transforms.Resize((512, 512)), torchvision.transforms.ToTensor(),
        torchvision.transforms.Normalize(mean=[.485, .456, .406], std=[.229, .224, .225])])
    tensor = transform(image).unsqueeze(0).numpy()
    exported = args.working / "growth.onnx"
    torch.onnx.export(model, torch.from_numpy(tensor), str(exported), opset_version=17,
                      input_names=["images"], output_names=["logits"], dynamo=False)
    check = parity(model, exported, tensor)
    publish("growth-resnet50-cls-v1", "生育期八分类 V1.0", "growth_stage_classification",
        source_path, exported, ["出苗期", "分蘖期", "拔节期", "孕穗期", "抽穗期", "开花期", "灌浆期", "成熟期"],
        {"type": "resize", "size": 512, "mean": [.485, .456, .406], "std": [.229, .224, .225],
         "output": "logits"}, check)


if __name__ == "__main__":
    main()
