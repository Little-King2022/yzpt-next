from __future__ import annotations

import csv
import hashlib
import json
import platform
from contextlib import ExitStack
from pathlib import Path
from typing import Callable

import numpy as np
import rasterio
from rasterio.errors import WindowError
from rasterio.features import geometry_window
from rasterio.warp import transform_geom
from rasterio.windows import Window

from ..core import UserError, inside, now
from ..plot_dependencies import sampling_dependency
from .catalog import ALGORITHMS, VERSION
from .kernel import calculate, summarize_plot, windows


def signature(path: Path) -> dict:
    info = path.stat()
    return {"size_bytes": info.st_size, "mtime_ns": info.st_mtime_ns}


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(root: Path, params: dict, progress: Callable) -> dict:
    """Compute immutable outputs. Only the parent Job transaction publishes database rows."""
    from ..gis import import_data

    source_path = inside(root, params["_input"]["path_rel"])
    if signature(source_path) != params["_input"]["file_signature"]:
        raise UserError("输入影像在提交后发生变化", "input_changed", 409)
    job_id = params["_job_id"]
    staging = inside(root, f"cache/{job_id}/phenotyping")
    staging.mkdir(parents=True, exist_ok=True)
    progress(0.01, "校验输入影像")
    digest = file_hash(source_path)
    algorithm_run_id = "measurement:" + job_id
    public_params = {key: value for key, value in params.items() if not key.startswith("_")}
    collection = params["_plots"]
    result: dict = {"datasets": [], "staged": {}, "measurements": [], "files": []}
    detector = None
    detection_features = []
    if "panicle_count" in params["algorithms"]:
        from .detection import PanicleDetector

        detector = PanicleDetector(params)
    with ExitStack() as stack:
        source = stack.enter_context(rasterio.open(source_path))
        height = None
        height_fields = {}
        if "plant_height" in params["algorithms"]:
            from .height import HeightReference

            height = HeightReference(stack, root, source, params, progress)
            evidence = height.evidence
            height_fields = {"ground_method": evidence["method"],
                             "growth_stage": params["_observation"]["data"].get("growth_stage")}
            if evidence["method"] == "fit":
                height_fields.update(ground_layout_version=evidence["layout_version"],
                                     ground_rmse_m=evidence["surface"]["rmse_m"])
            else:
                dtm = evidence["dtm"]
                height_fields.update(ground_dataset_id=dtm["id"], ground_dataset_name=dtm["name"],
                                     ground_dependency=dtm["dependency"], ground_sha256=evidence["dtm_sha256"])
        if source.crs is None:
            raise UserError("输入影像缺少坐标系", "missing_georeference")
        for index, feature in enumerate(collection["features"]):
            geometry = transform_geom(collection["crs"], source.crs, feature["geometry"])
            dependency = sampling_dependency(feature, collection["crs"], geometry, source.crs.to_string())
            summaries = summarize_plot(source, feature, collection["crs"], params, geometry=geometry,
                                       height=height)
            if detector is not None:
                detection, boxes = detector.plot(source, feature, collection["crs"],
                    lambda value, message: progress(0.05 + (index + value) /
                        len(collection["features"]) * 0.50, message))
                summaries["panicle_count"] = detection
                detection_features.extend(boxes)
            for trait, stats in summaries.items():
                identity = hashlib.sha256(f"{job_id}:{feature['id']}:{trait}".encode()).hexdigest()
                result["measurements"].append({
                    "id": identity, "observation_id": params["observation_id"],
                    "experiment_id": params["_observation"]["parent_id"],
                    "observed_at": params["_observation"]["data"]["observed_at"],
                    "plot_id": str(feature["id"]),
                    "plot_code": feature["properties"]["plot_code"],
                    "plot_properties": feature["properties"],
                    "trait": trait,
                    "trait_label": params["expression_name"] if trait == "band_math" else ALGORITHMS[trait]["name"],
                    "unit": params["expression_unit"] if trait == "band_math" else ALGORITHMS[trait]["unit"],
                    "value": stats["mean"], **stats, **dependency,
                    **(height_fields if trait == "plant_height" else {}),
                    "source_dependency": params.get("_source_dependency"),
                    "job_id": job_id, "algorithm_run_id": algorithm_run_id,
                    "algorithm_version": VERSION, "plot_revision": collection["revision"],
                    **({"model": detector.model} if trait == "panicle_count" and detector else {}),
                    **({"band_semantics": params.get("_band_semantics", {})}
                       if trait == "band_math" else {}),
                    "dataset_id": params["dataset_id"], "input_sha256": digest,
                    "geometry_sha256": hashlib.sha256(json.dumps(feature["geometry"],
                        sort_keys=True).encode()).hexdigest(), "params": public_params,
                })
            progress(0.05 + (index + 1) / len(collection["features"]) * 0.50, "逐小区统计")

        derived = [key for key in params["algorithms"] if key not in {"zonal_stats", "panicle_count"}]
        try:
            evidence_extent = geometry_window(source, [transform_geom(
                collection["crs"], source.crs, feature["geometry"])
                for feature in collection["features"]])
        except WindowError:
            evidence_extent = None
        if derived and evidence_extent is not None:
            working = staging / "indices.tif"
            profile = source.profile.copy()
            profile.update(driver="GTiff", count=len(derived), dtype="float32", nodata=-9999,
                           width=int(evidence_extent.width), height=int(evidence_extent.height),
                           transform=source.window_transform(evidence_extent),
                           tiled=True, blockxsize=512, blockysize=512,
                           compress="none", BIGTIFF="IF_SAFER")
            # This temporary raster is encoded once by import_data's final COG writer.
            profile.pop("photometric", None)
            if height:
                from pyproj import CRS

                profile["crs"] = CRS.from_user_input(source.crs).to_2d()
            with rasterio.open(working, "w", **profile) as destination:
                for index, key in enumerate(derived, 1):
                    destination.set_band_description(index, key)
                    if key == "plant_height":
                        destination.set_band_unit(index, "m")
                total = max(1, ((int(evidence_extent.width) + 511) // 512)
                            * ((int(evidence_extent.height) + 511) // 512))
                for index, window in enumerate(windows(evidence_extent)):
                    outputs = calculate(source, window, params, height)
                    target_window = Window(window.col_off - evidence_extent.col_off,
                                           window.row_off - evidence_extent.row_off,
                                           window.width, window.height)
                    for band, key in enumerate(derived, 1):
                        values, valid = outputs[key]
                        destination.write(np.where(valid, values, -9999).astype("float32"),
                                          band, window=target_window)
                    progress(0.55 + (index + 1) / total * 0.20, "生成表型栅格")
            imported = import_data(root, {"path": str(working), "kind": "raster",
                                         "_job_id": job_id},
                                   lambda value, message: progress(0.75 + value * 0.20, message))
            dataset = imported["dataset"]
            label = "冠层高度（m）" if derived == ["plant_height"] else "表型指数"
            dataset.update(name=params.get("name") or label + " · " + params["_observation"]["name"],
                           role="derived", observation_id=params["observation_id"])
            dataset["meta"]["bands"] = [
                {"index": index,
                 "name": params["expression_name"] if key == "band_math" else ALGORITHMS[key]["name"],
                 "role": key, "unit": params["expression_unit"] if key == "band_math"
                 else "m" if key == "plant_height" else "binary" if key == "coverage" else "1"}
                for index, key in enumerate(derived, 1)]
            dataset["meta"]["data_role"] = "canopy_height" if derived == ["plant_height"] else "phenotype_index"
            dataset["meta"]["provenance"] = {
                "algorithm_run_id": algorithm_run_id, "job_id": job_id,
                "source_dataset_id": params["dataset_id"], "input_sha256": digest,
                "params": public_params, "algorithm_version": VERSION,
            }
            if height:
                dataset["meta"]["provenance"]["ground_reference"] = height.evidence
            dataset["style"] = dataset.get("style", {}) | {"bands": [1], "visible": True}
            result["datasets"].append(dataset)
            result["staged"].update(imported["staged"])

        if height:
            height.check_input()
        environment = {"python": platform.python_version(), "numpy": np.__version__,
                       "rasterio": rasterio.__version__, "gdal": rasterio.__gdal_version__}
        input_snapshot = params["_input"] | {"sha256": digest, "crs": source.crs.to_string(),
            "scales": list(source.scales), "offsets": list(source.offsets),
            "nodata": source.nodata if source.nodata is None or np.isfinite(source.nodata) else None,
            "resolution": list(source.res)}
        if detector is not None:
            temporary = staging / "panicle-detections.geojson"
            relative = f"results/phenotyping/{job_id}/panicle-detections.geojson"
            temporary.write_text(json.dumps({"type": "FeatureCollection",
                "features": detection_features, "crs": source.crs.to_string(),
                "model": detector.model, "agricultural_accuracy": "unverified"},
                ensure_ascii=False, allow_nan=False), encoding="utf-8")
            result["staged"][temporary.relative_to(root).as_posix()] = relative
            result["files"].append(relative)
    if signature(source_path) != params["_input"]["file_signature"]:
        raise UserError("输入影像在计算期间发生变化", "input_changed", 409)
    algorithm_run = {"id": algorithm_run_id, "job_id": job_id, "created_at": now(),
        "observation_id": params["observation_id"], "version": VERSION,
        "algorithms": params["algorithms"], "params": public_params,
        "input_snapshot": input_snapshot, "plot_revision": collection["revision"],
        "plot_snapshot": collection, "environment": environment,
        "definitions": {"boundary": "pixel center inside polygon; all_touched=false",
            "coverage_denominator": "finite, unmasked, nonnegative RGB with positive RGB sum",
            "coverage_numerator": "normalized ExG strictly greater than threshold",
            "shadow": "excluded only when mean scaled RGB < shadow_threshold and threshold > 0",
            "exg_population": "all valid RGB pixels; not restricted to vegetation",
            "std": "population standard deviation"}}
    result["algorithm_run"] = algorithm_run
    if height:
        algorithm_run["ground_reference"] = height.evidence
        algorithm_run["definitions"]["plant_height"] = (
            "P95 of paired finite DSM minus ground pixels in metres; signed heights; "
            "DTM bilinear on DSM grid or MAD-clipped ridge quadratic within inlier seed hull.")
    if detector is not None:
        algorithm_run["model"] = detector.model
        algorithm_run["definitions"]["panicle_count"] = (
            "640px tiles, 128px overlap, RGB / 255, letterbox, per-tile and cross-tile IoU NMS; "
            "center strictly inside saved polygon and valid source pixel; count is not calibrated density")
    if "band_math" in params["algorithms"]:
        algorithm_run["definitions"]["band_math"] = {
            "expression": params["expression"], "name": params["expression_name"],
            "unit": params["expression_unit"], "source": params["formula_source"],
            "bands": params["_expression_bands"],
            "band_values": "GDAL band scale and offset applied; mask intersection; non-finite is missing"}
    from .identity import measurement_identity

    for measurement in result["measurements"]:
        measurement.update(measurement_identity(measurement))
    for suffix in ("json", "csv"):
        temporary = staging / ("measurements." + suffix)
        relative = f"results/phenotyping/{job_id}/measurements.{suffix}"
        if suffix == "json":
            temporary.write_text(json.dumps({"algorithm_run": algorithm_run,
                                             "measurements": result["measurements"]},
                                            ensure_ascii=False, allow_nan=False), encoding="utf-8")
        else:
            columns = ["plot_code", "trait", "trait_label", "value", "unit", "min", "max", "std",
                       "count", "valid_pixel_count", "vegetation_pixel_count", "qc",
                       "observation_id", "plot_id", "job_id", "algorithm_run_id", "input_sha256",
                       "variable_id", "method_signature", "analysis_key", "observed_at", "growth_stage",
                       "ground_method", "ground_dataset_id", "ground_rmse_m"]
            with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
                writer.writeheader()
                for measurement in result["measurements"]:
                    writer.writerow(measurement | {"qc": ";".join(measurement["qc"])})
        result["staged"][temporary.relative_to(root).as_posix()] = relative
        result["files"].append(relative)
    result["measurement_count"] = len(result["measurements"])
    result["algorithm_run_id"] = algorithm_run_id
    progress(0.99, "保存测量证据")
    return result
