from __future__ import annotations

import csv
import hashlib
import json
import platform
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.errors import WindowError
from rasterio.features import geometry_mask, geometry_window
from rasterio.warp import transform_geom
from shapely.geometry import Polygon, shape

from ..core import UserError, inside, now
from ..phenotyping import file_hash, signature
from ..phenotyping.kernel import windows
from ..plot_dependencies import sampling_dependency
from .catalog import ALGORITHMS, MEASUREMENT_LABELS
from .inference import RuntimeModel, to_rgb

VERSION = "1.0.0"


def __getattr__(name: str):
    if name == "grayscale_threshold":
        from .lodging import grayscale_threshold

        globals()[name] = grayscale_threshold
        return grayscale_threshold
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def plot_window(source, geometry: dict, indexes: list[int], extent):
    ratio = min(1, 2048 / max(extent.width, extent.height))
    height, width = max(1, round(extent.height * ratio)), max(1, round(extent.width * ratio))
    raw = source.read(indexes, window=extent, out_shape=(3, height, width), masked=True,
                      resampling=Resampling.bilinear)
    affine = source.window_transform(extent) * rasterio.Affine.scale(extent.width / width,
                                                                    extent.height / height)
    within = geometry_mask([geometry], (height, width), affine, invert=True, all_touched=False)
    valid = ~np.ma.getmaskarray(raw).any(axis=0) & np.isfinite(raw.data).all(axis=0) & within
    if not valid.any():
        return None, valid, affine, {}
    rgb, scaling = to_rgb(raw.filled(0), valid)
    return rgb, valid, affine, scaling | {"source_window": [int(extent.col_off), int(extent.row_off),
        int(extent.width), int(extent.height)], "preview_shape": [height, width],
        "resampling": "bilinear", "outside_polygon": "RGB 114"}


def run(root: Path, params: dict, progress) -> dict:
    if params["algorithm"] == "semantic_coverage":
        from .semantic import run as run_semantic

        return run_semantic(root, params, progress)
    from ..gis import import_data
    from .lodging import grayscale_threshold

    path = inside(root, params["_input"]["path_rel"])
    if signature(path) != params["_input"]["file_signature"]:
        raise UserError("输入影像在提交后发生变化", "input_changed", 409)
    digest = file_hash(path)
    job_id = params["_job_id"]
    algorithm = ALGORITHMS[params["algorithm"]]
    staging = inside(root, f"cache/{job_id}/legacy-models")
    staging.mkdir(parents=True, exist_ok=True)
    runtime = RuntimeModel(params | {"_profile_prefix": str(staging / "ort-profile")}) if algorithm["model_id"] else None
    result = {"measurements": [], "datasets": [], "files": [], "staged": {}}
    all_detections = []
    collection = params["_plots"]
    public_params = {key: value for key, value in params.items() if not key.startswith("_")}
    algorithm_run_id = "legacy:" + job_id
    with rasterio.open(path) as source:
        indexes = [params["band_map"][role] for role in ("red", "green", "blue")]
        raster_footprint = Polygon([source.transform * point for point in [
            (0, 0), (source.width, 0), (source.width, source.height), (0, source.height)]])
        for index, feature in enumerate(collection["features"]):
            geometry = transform_geom(collection["crs"], source.crs, feature["geometry"])
            polygon = shape(geometry)
            flags = ["agricultural_accuracy_unverified", *(runtime.qc if runtime else [])]
            if not raster_footprint.buffer(min(source.res) * 1e-7).covers(polygon):
                flags.append("partial_raster_coverage")
            identity = hashlib.sha256(f"{job_id}:{feature['id']}:{params['algorithm']}".encode()).hexdigest()
            measurement = {"id": identity, "observation_id": params["observation_id"],
                "experiment_id": params["_observation"]["parent_id"],
                "observed_at": params["_observation"]["data"]["observed_at"],
                "plot_id": str(feature["id"]), "plot_code": feature["properties"]["plot_code"],
                "plot_properties": feature["properties"], "trait": params["algorithm"],
                "trait_label": MEASUREMENT_LABELS.get(params["algorithm"], algorithm["name"]),
                "unit": algorithm["unit"],
                "value": None, "value_text": None, "mean": None, "min": None, "max": None,
                "std": None, "count": 0, "valid_pixel_count": 0, "vegetation_pixel_count": None,
                "qc": flags, "job_id": job_id, "algorithm_run_id": algorithm_run_id,
                "algorithm_version": VERSION, "plot_revision": collection["revision"],
                "dataset_id": params["dataset_id"], "input_sha256": digest, "params": public_params,
                "model": runtime.model if runtime else None, "input_resolution": list(source.res),
                "input_crs": source.crs.to_string(), "severity": None,
                "source_dependency": params.get("_source_dependency"),
                **sampling_dependency(feature, collection["crs"], geometry, source.crs.to_string())}
            try:
                extent = geometry_window(source, [geometry])
            except WindowError:
                flags.append("outside_raster")
                result["measurements"].append(measurement)
                continue
            valid_pixels, footprint = 0, 0
            for window in windows(extent):
                raw = source.read(indexes, window=window, masked=True)
                within = geometry_mask([geometry], (int(window.height), int(window.width)),
                                       source.window_transform(window), invert=True, all_touched=False)
                valid = ~np.ma.getmaskarray(raw).any(axis=0) & np.isfinite(raw.data).all(axis=0)
                valid_pixels += int((valid & within).sum())
                footprint += int(within.sum())
            measurement["valid_pixel_count"] = valid_pixels
            if not valid_pixels:
                flags.append("no_valid_pixels")
                result["measurements"].append(measurement)
                continue
            if valid_pixels < params["min_valid_pixels"]:
                flags.append("low_pixel_count")
            if valid_pixels < footprint * 0.5:
                flags.append("high_invalid_fraction")
            rgb, valid, affine, scaling = plot_window(source, geometry, indexes, extent)
            if rgb is None:
                flags.append("no_valid_preview_pixels")
                result["measurements"].append(measurement)
                continue
            if scaling.get("method") != "identity_uint8":
                flags.append("radiometric_scaling_unverified")
            preview = staging / f"input-{index}.png"
            Image.fromarray(rgb).save(preview)
            preview_ref = f"results/legacy-models/{job_id}/input-{index}.png"
            result["staged"][preview.relative_to(root).as_posix()] = preview_ref
            result["files"].append(preview_ref)
            measurement["preview_ref"] = preview_ref
            measurement["input_scaling"] = scaling
            if algorithm["output_kind"] == "detection":
                detections, scales = runtime.detect(source, extent, polygon, feature, indexes,
                    lambda value, message: progress((index + value) / len(collection["features"]) * .9, message))
                all_detections.extend(detections)
                total = len(detections)
                measurement.update(value=total, mean=total, min=total, max=total, std=0, count=total,
                    class_counts={label: sum(item["properties"]["class_name"] == label for item in detections)
                                  for label in runtime.classes}, input_scaling=scales)
            elif algorithm["output_kind"] == "classification":
                flags.append("classification_crop_domain_unverified")
                label, probabilities, chosen = runtime.classify(rgb)
                measurement.update(value_text=label, class_probabilities=probabilities,
                                   predicted_class_id=chosen["class_id"], confidence=chosen["confidence"],
                                   count=valid_pixels)
            else:
                flags.extend(["legacy_heuristic_unvalidated", "window_local_threshold"])
                binary, eligible, method = grayscale_threshold(rgb, valid)
                total = int(eligible.sum())
                positive = int(binary[eligible].sum())
                measurement.update(value=100 * positive / total if total else None,
                    mean=100 * positive / total if total else None, min=0, max=100,
                    std=None, count=total, positive_pixel_count=positive, method=method,
                    trait_label="倒伏阈值法 · 灰度亮区比例")
                working = staging / f"lodging-{index}.tif"
                with rasterio.open(working, "w", driver="GTiff", width=binary.shape[1],
                                   height=binary.shape[0], count=1, dtype="uint8", crs=source.crs,
                                   transform=affine, nodata=255) as destination:
                    destination.write(np.where(eligible, binary, 255).astype("uint8"), 1)
                imported = import_data(root, {"path": str(working), "kind": "raster", "_job_id": job_id},
                                       lambda *_: None)
                dataset = imported["dataset"]
                dataset.update(name="灰度阈值掩膜 · " + feature["properties"]["plot_code"],
                               observation_id=params["observation_id"], role="derived")
                dataset["meta"]["data_role"] = "legacy_heuristic_mask"
                dataset["meta"]["provenance"] = {"algorithm_run_id": algorithm_run_id,
                    "job_id": job_id, "input_sha256": digest, "method": method}
                dataset["style"] = dataset.get("style", {}) | {"visible": False, "bands": [1]}
                result["datasets"].append(dataset)
                result["staged"].update(imported["staged"])
            result["measurements"].append(measurement)
            progress((index + 1) / len(collection["features"]) * .95, "保存模型结果")
        crs = source.crs.to_string()
    if signature(path) != params["_input"]["file_signature"]:
        raise UserError("输入影像在计算期间发生变化", "input_changed", 409)
    if runtime:
        profile_path = runtime.finish()
        for measurement in result["measurements"]:
            measurement["qc"] = list(dict.fromkeys([*measurement["qc"], *runtime.qc]))
        if profile_path:
            relative = f"results/legacy-models/{job_id}/ort-profile.json"
            result["staged"][profile_path.relative_to(root).as_posix()] = relative
            result["files"].append(relative)
    algorithm_run = {"id": algorithm_run_id, "observation_id": params["observation_id"],
        "job_id": job_id, "created_at": now(), "version": VERSION, "algorithms": [params["algorithm"]],
        "params": public_params, "input_snapshot": params["_input"] | {"sha256": digest},
        "plot_snapshot": collection, "plot_revision": collection["revision"],
        "model": runtime.model if runtime else None, "environment": {"python": platform.python_version(),
            "rasterio": rasterio.__version__, "numpy": np.__version__},
        "definitions": {"classification": "categorical label and actual class probabilities; not numerical leaf age",
                        "detection": "class-aware cross-tile NMS, center in saved polygon; counts are not severity",
                        "agricultural_accuracy": "unverified"}}
    evidence = {}
    if algorithm["output_kind"] == "detection":
        evidence["detections.geojson"] = {"type": "FeatureCollection", "features": all_detections,
                                          "crs": crs, "model": runtime.model}
    return write_evidence(root, staging, job_id, algorithm_run, result, progress, evidence)


def write_evidence(
    root: Path, staging: Path, job_id: str, algorithm_run: dict, result: dict, progress,
    additional: dict | None = None,
) -> dict:
    result.update(algorithm_run=algorithm_run, algorithm_run_id=algorithm_run["id"],
                  measurement_count=len(result["measurements"]))
    evidence = {"results.json": {"algorithm_run": algorithm_run, "measurements": result["measurements"]}}
    evidence.update(additional or {})
    for name, payload in evidence.items():
        temporary = staging / name
        temporary.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        relative = f"results/legacy-models/{job_id}/{name}"
        result["staged"][temporary.relative_to(root).as_posix()] = relative
        result["files"].append(relative)
    temporary = staging / "measurements.csv"
    columns = ["plot_code", "trait", "trait_label", "value", "value_text", "confidence", "unit",
               "valid_pixel_count", "qc", "job_id", "algorithm_run_id", "input_sha256"]
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(item | {"qc": ";".join(item["qc"])} for item in result["measurements"])
    relative = f"results/legacy-models/{job_id}/measurements.csv"
    result["staged"][temporary.relative_to(root).as_posix()] = relative
    result["files"].append(relative)
    progress(1, "模型分析完成")
    return result
