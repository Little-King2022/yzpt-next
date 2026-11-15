"""Private M4 acceptance; original assets are read-only, all writes stay under artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import psutil
import rasterio
from fastapi.testclient import TestClient
from loguru import logger
from pyproj import Transformer
from rasterio.warp import calculate_default_transform, transform_bounds
from shapely import intersects_xy
from shapely.geometry import mapping, shape
from shapely.ops import transform

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.api import create_app
from app.core import Settings, inside

TARGET = ROOT / "artifacts/real-acceptance"
OVERHEAD_MB = 1024


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_raster(path: Path, cog: bool = True) -> dict:
    with rasterio.open(path) as src:
        result = {
            "bytes": path.stat().st_size,
            "width": src.width,
            "height": src.height,
            "count": src.count,
            "dtype": src.dtypes[0],
            "crs": src.crs.to_string(),
            "transform": list(src.transform),
            "bounds": list(src.bounds),
            "block_shapes": src.block_shapes,
            "overviews": src.overviews(1),
            "layout": src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT"),
            "image_structure": src.tags(ns="IMAGE_STRUCTURE"),
            "compression": src.compression.name if src.compression else None,
            "descriptions": src.descriptions,
        }
        result["georeferenced"] = src.crs is not None and not src.transform.is_identity
        result["valid"] = result["georeferenced"] and all(
            x <= 512 and y <= 512 for x, y in src.block_shapes
        )
        if cog:
            result["valid"] = (
                result["valid"]
                and result["layout"] == "COG"
                and bool(result["overviews"])
            )
        else:
            result["valid"] = result["valid"] and result["compression"] == "deflate"
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plots", choices=["auto-label", "saved"], default="auto-label"
    )
    parser.add_argument("--cache-mode", choices=["auto", "manual"], default="auto")
    parser.add_argument("--cache-mb", type=int, default=512)
    args = parser.parse_args()
    started_at = datetime.now(UTC)
    run = TARGET / "m4" / started_at.strftime("%Y%m%dT%H%M%S%fZ")
    run.mkdir(parents=True)
    previous = json.loads((TARGET / "report.json").read_text("utf-8"))
    manifest = json.loads(
        (ROOT / "resources/cache/real-inputs.json").read_text("utf-8")
    )
    original_root = Path(previous["workspace"]).resolve()
    assert original_root.is_relative_to(TARGET.resolve()), original_root
    with sqlite3.connect(
        f"file:{(original_root / 'yzpt.db').as_posix()}?mode=ro", uri=True
    ) as db:
        records = [
            {"id": id_, "parent_id": parent, "name": name, "data": json.loads(data)}
            for id_, parent, name, data in db.execute(
                "SELECT id,parent_id,name,data FROM entity WHERE kind='dataset' AND deleted_at IS NULL"
            )
        ]
        ms = next(
            row for row in records if row["id"] == previous["imports"][1]["dataset_id"]
        )
        rgb = next(
            row for row in records if row["id"] == previous["imports"][0]["dataset_id"]
        )
        plots = [
            {
                "id": id_,
                "geometry": json.loads(geom),
                "crs": crs,
                "data": json.loads(data),
            }
            for id_, geom, crs, data in db.execute(
                "SELECT id,geom,crs,data FROM plot WHERE observation_id=? ORDER BY plot_code",
                (rgb["parent_id"],),
            )
        ]
    plot_source = {"kind": "saved", "workspace": str(original_root)}
    if args.plots == "auto-label":
        prediction_file = TARGET / "predictions-cuda-0.geojson"
        predictions = json.loads(prediction_file.read_text("utf-8"))
        plots = [
            {
                "id": feature.get("id") or f"prediction-{index}",
                "geometry": feature["geometry"],
                "crs": predictions["crs"],
                "data": feature.get("properties", {}),
            }
            for index, feature in enumerate(predictions["features"], 1)
        ]
        plot_source = {
            "kind": "original auto-label result",
            "path": str(prediction_file),
            "sha256": digest(prediction_file),
        }
    assert len(plots) >= 28, f"Expected at least 28 real plots, found {len(plots)}"
    report: dict = {
        "started_at": started_at.isoformat(),
        "run_directory": str(run),
        "status": "running",
        "issues": [],
        "plot_source": plot_source,
        "jobs": {},
        "inputs": {},
        "measurement": {
            "worker_only": True,
            "sample_interval_seconds": 0.02,
            "process_overhead_allowance_mb": OVERHEAD_MB,
            "peak": "max(sampled RSS, Windows peak_wset); absolute, no baseline subtraction",
            "worker_configuration": "revised D-41 parent-computed runtime; cache budget + 1024 MiB; no measurement tuning",
            "requested_mode": args.cache_mode,
            "requested_manual_mb": args.cache_mb
            if args.cache_mode == "manual"
            else None,
        },
    }

    def write_report():
        report_file = run / "report.json"
        report_file.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
        )
        (TARGET / "m4-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
        )
        suffix = "auto" if args.cache_mode == "auto" else f"manual-{args.cache_mb}"
        (TARGET / f"m4-{suffix}-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
        )

    app = create_app("m4-private", "m4-private-desktop", Settings(run / "settings"))
    with TestClient(app, headers={"Authorization": "Bearer m4-private"}) as client:

        def request(method, path, **kwargs):
            response = client.request(method, "/api/v1" + path, **kwargs)
            assert response.status_code == 200, response.text
            return response.json()

        requested = {
            "gdal_cache_mode": args.cache_mode,
            "gdal_cache_mb": args.cache_mb if args.cache_mode == "manual" else None,
        }
        report["settings"] = request("PUT", "/settings", json={"jobs": requested})[
            "jobs"
        ]
        report["resources_at_open"] = request("GET", "/system/resources")

        workspace = run / "中文 M4 验收项目"
        app.state.access.grant(str(workspace))
        request(
            "POST",
            "/workspace/create",
            json={
                "path": str(workspace),
                "name": "M4 真实预处理",
                "region_code": "320682",
            },
        )
        experiment = request("POST", "/experiments", json={"name": "M4 真实验收"})
        sensors = request("GET", "/sensors")
        observation = request(
            "POST",
            "/observations",
            json={
                "experiment_id": experiment["id"],
                "name": "已导入真实 COG",
                "observed_at": started_at.isoformat(),
                "sensor_profile_id": sensors[0]["id"],
            },
        )
        ws = app.state.workspace
        fingerprints = {}
        for key, record in [("multispectral", ms), ("rgb", rgb)]:
            source = inside(original_root, record["data"]["path_rel"])
            fingerprints[source] = digest(source)
            destination = inside(workspace, record["data"]["path_rel"])
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, destination)
                method = "hardlink; raster readers open read-only"
            except OSError:
                shutil.copyfile(source, destination)
                method = "copy"
            ws.add(
                "dataset",
                record["data"] | {"id": record["id"], "name": record["name"]},
                observation["id"],
                record["id"],
            )
            original_input = next(
                row for row in manifest if Path(row["path"]).stem == record["name"]
            )
            report["inputs"][key] = inspect_raster(source) | {
                "dataset_id": record["id"],
                "source_cog": str(source),
                "source_original_bytes": original_input["bytes"],
                "sha256": fingerprints[source],
                "isolation": method,
            }
        assert (
            report["inputs"]["multispectral"]["source_original_bytes"] == 1_044_801_286
        )
        assert report["inputs"]["multispectral"]["count"] == 5
        rgb_crs = rgb["data"]["crs"]
        field = request(
            "POST",
            "/fields",
            json={
                "observation_id": observation["id"],
                "name": "已保存真实小区",
                "crs": rgb_crs,
            },
        )
        saved = request(
            "POST",
            "/plots:batch",
            json={
                "observation_id": observation["id"],
                "field_id": field["id"],
                "crs": rgb_crs,
                "revision": 0,
                "ignore_overlaps": True,
                "features": [
                    {
                        "geometry": mapping(
                            transform(
                                Transformer.from_crs(
                                    row["crs"], rgb_crs, always_xy=True
                                ).transform,
                                shape(row["geometry"]),
                            )
                        ),
                        "properties": {
                            "name": row["data"].get("name", ""),
                            "source": row["data"].get("source", "auto"),
                            "original_plot_id": row["id"],
                        },
                    }
                    for row in plots
                ],
            },
        )
        geometries = {
            feature["id"]: shape(feature["geometry"]) for feature in saved["features"]
        }
        report["saved_plot_count"] = len(geometries)

        def job(name: str, params: dict) -> dict:
            observed = {
                "sampled_rss_peak_bytes": 0,
                "windows_peak_wset_bytes": 0,
                "samples": 0,
                "worker_pid": None,
            }
            stop = threading.Event()
            start = time.perf_counter()
            submitted = request(
                "POST",
                "/jobs",
                json={
                    "type": "preprocess",
                    "params": params | {"observation_id": observation["id"]},
                },
            )
            identifier = submitted["id"]

            def sample():
                process = None
                while not stop.is_set():
                    try:
                        if process is None:
                            control = app.state.jobs.active.get(identifier)
                            worker = control.get("process") if control else None
                            if worker is not None and worker.pid:
                                observed["worker_pid"] = worker.pid
                                process = psutil.Process(worker.pid)
                        if process is not None:
                            memory = process.memory_info()
                            observed["sampled_rss_peak_bytes"] = max(
                                observed["sampled_rss_peak_bytes"], memory.rss
                            )
                            observed["windows_peak_wset_bytes"] = max(
                                observed["windows_peak_wset_bytes"],
                                getattr(memory, "peak_wset", 0),
                            )
                            observed["samples"] += 1
                    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
                        pass
                    stop.wait(0.02)

            thread = threading.Thread(target=sample, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 1800
                while True:
                    current = next(
                        row
                        for row in request("GET", "/jobs")
                        if row["id"] == identifier
                    )
                    if (
                        current["state"] in ("failed", "cancelled", "succeeded")
                        and identifier not in app.state.jobs.active
                    ):
                        break
                    if time.monotonic() > deadline:
                        request("POST", f"/jobs/{identifier}:cancel")
                        raise TimeoutError(name)
                    time.sleep(0.1)
            finally:
                stop.set()
                thread.join()
                peak = max(
                    observed["sampled_rss_peak_bytes"],
                    observed["windows_peak_wset_bytes"],
                )
                runtime = current.get("runtime") or {}
                cache_mb = runtime.get("gdal_cache_mb")
                limit = (
                    (cache_mb + OVERHEAD_MB) * 1024**2
                    if isinstance(cache_mb, int)
                    else 0
                )
                report["jobs"][name] = observed | {
                    "job_id": identifier,
                    "wall_seconds": time.perf_counter() - start,
                    "peak_working_set_bytes": peak,
                    "runtime": runtime,
                    "mode": runtime.get("mode"),
                    "effective_cache_mb": cache_mb,
                    "memory_limit_bytes": limit,
                    "within_memory_limit": peak <= limit,
                }
                write_report()
            assert observed["samples"] > 0, "No worker memory samples captured"
            assert isinstance(cache_mb, int), "Job has no recorded runtime cache budget"
            report["jobs"][name]["state"] = current["state"]
            report["jobs"][name]["items"] = (
                current.get("result", {}).get("items", [])
                if current.get("result")
                else []
            )
            if peak > limit:
                # Informational only (D-42): no memory pass/fail during development.
                report.setdefault("notes", []).append(
                    f"{name}: peak working set {peak} bytes above cache + overhead {limit}"
                )
            assert current["state"] == "succeeded", current
            print(
                f"{name}: {report['jobs'][name]['wall_seconds']:.3f}s, worker peak {peak} bytes, runtime cache {cache_mb} MB ({runtime.get('mode')})",
                flush=True,
            )
            return current["result"]["datasets"][0]

        def attempt(name, action):
            try:
                action()
            except Exception as error:  # noqa: BLE001 -- Report failures and continue remaining real jobs.
                logger.exception("M4 acceptance step failed")
                report["issues"].append(f"{name}: {type(error).__name__}: {error}")
                print(report["issues"][-1], flush=True)
            write_report()

        def reproject():
            west, south, east, north = ms["data"]["bbox"]
            recommendations = request(
                "GET",
                "/crs",
                params={"near": f"{(west + east) / 2},{(south + north) / 2}"},
            )
            target = next(
                item
                for item in recommendations
                if item["recommended"]
                and item["name"].startswith("CGCS2000 / 3-degree Gauss-Kruger")
            )
            report["recommended_crs"] = target
            dataset = job(
                "reproject",
                {
                    "tool": "reproject",
                    "crs": target["code"],
                    "inputs": [{"dataset_id": ms["id"]}],
                    "name": "多光谱 CGCS2000",
                },
            )
            output = inside(workspace, dataset["path_rel"])
            details = inspect_raster(output)
            with (
                rasterio.open(inside(workspace, ms["data"]["path_rel"])) as source,
                rasterio.open(output) as dst,
            ):
                expected, width, height = calculate_default_transform(
                    source.crs,
                    target["code"],
                    source.width,
                    source.height,
                    *source.bounds,
                )
                back = transform_bounds(
                    dst.crs, source.crs, *dst.bounds, densify_pts=101
                )
                delta = [back[i] - source.bounds[i] for i in range(4)]
                tolerances = [
                    2 * source.res[0]
                    + 0.05 * (source.bounds.right - source.bounds.left),
                    2 * source.res[1]
                    + 0.05 * (source.bounds.top - source.bounds.bottom),
                ] * 2
                bounds_valid = all(
                    abs(value) <= tolerance
                    for value, tolerance in zip(delta, tolerances, strict=True)
                )
                grid_valid = (
                    dst.crs.to_string() == target["code"]
                    and dst.width == width
                    and dst.height == height
                    and dst.transform.almost_equals(expected)
                )
                details.update(
                    bounds_back_to_source=back,
                    source_bounds=list(source.bounds),
                    bounds_delta_source_units=delta,
                    bounds_delta_source_pixels=[
                        delta[i] / source.res[i % 2] for i in range(4)
                    ],
                    bounds_tolerance_source_units=tolerances,
                    bounds_valid=bounds_valid,
                    expected_grid_valid=grid_valid,
                )
            report["jobs"]["reproject"]["output"] = details
            assert details["valid"] and bounds_valid and grid_valid, details

        def plot_split():
            dataset = job(
                "plot_split",
                {
                    "tool": "plot_split",
                    "inputs": [{"dataset_id": rgb["id"]}],
                    "mask_outside": True,
                },
            )
            directory = inside(workspace, dataset["path_rel"])
            items = dataset["meta"]["items"]
            assert json.loads((directory / "index.json").read_text("utf-8")) == items
            checks = []
            with rasterio.open(inside(workspace, rgb["data"]["path_rel"])) as original:
                for item in items:
                    path = inside(workspace, item["path_rel"])
                    details = inspect_raster(path, cog=False)
                    count, outside, mismatched = 0, 0, 0
                    geometry = geometries[item["plot_id"]].buffer(
                        max(original.res) * 1e-6
                    )
                    with rasterio.open(path) as crop:
                        for _, window in crop.block_windows(1):
                            values = crop.read(window=window, masked=True)
                            valid = np.any(~np.ma.getmaskarray(values), axis=0)
                            rows, columns = np.nonzero(valid)
                            if not rows.size:
                                continue
                            affine = crop.window_transform(window)
                            xs = (
                                affine.c
                                + (columns + 0.5) * affine.a
                                + (rows + 0.5) * affine.b
                            )
                            ys = (
                                affine.f
                                + (columns + 0.5) * affine.d
                                + (rows + 0.5) * affine.e
                            )
                            count += len(rows)
                            outside += int(
                                np.count_nonzero(~intersects_xy(geometry, xs, ys))
                            )
                            expected = next(original.sample([(xs[0], ys[0])]))
                            mismatched += int(
                                not np.array_equal(
                                    values.data[:, rows[0], columns[0]], expected
                                )
                            )
                    checks.append(
                        {
                            "plot_code": item["plot_code"],
                            "bytes": details["bytes"],
                            "geotiff_valid": details["valid"],
                            "valid_pixels": count,
                            "outside_plot_pixels": outside,
                            "source_sample_mismatches": mismatched,
                        }
                    )
            report["jobs"]["plot_split"]["output"] = {
                "bytes": sum(file.stat().st_size for file in directory.iterdir()),
                "count": len(items),
                "format": "tiled deflate GeoTIFF, not COG (D-38)",
                "crops": checks,
                "index_matches": True,
                "boundary_tolerance_source_pixels": 1e-6,
            }
            assert len(checks) >= 28 and len(checks) == len(geometries), (
                f"Requested {len(geometries)} plots, produced {len(checks)}; "
                f"failed items: {[item for item in report['jobs']['plot_split']['items'] if item['state'] == 'failed']}"
            )
            assert all(
                item["geotiff_valid"]
                and item["valid_pixels"]
                and not item["outside_plot_pixels"]
                and not item["source_sample_mismatches"]
                for item in checks
            ), checks

        def stack_bands():
            bands = []
            for index in (1, 5):
                name = f"extract_band_{index}"
                dataset = job(
                    name,
                    {
                        "tool": "stack",
                        "inputs": [{"dataset_id": ms["id"], "bands": [index]}],
                        "name": f"多光谱 B{index}",
                    },
                )
                report["jobs"][name]["output"] = inspect_raster(
                    inside(workspace, dataset["path_rel"])
                )
                assert (
                    report["jobs"][name]["output"]["count"] == 1
                    and report["jobs"][name]["output"]["valid"]
                )
                bands.append(dataset)
            output = job(
                "stack",
                {
                    "tool": "stack",
                    "inputs": [{"dataset_id": item["id"]} for item in bands],
                    "name": "多光谱 B1+B5",
                },
            )
            path = inside(workspace, output["path_rel"])
            details = inspect_raster(path)
            mismatches, pixels = 0, 0
            with (
                rasterio.open(path) as dst,
                rasterio.open(inside(workspace, ms["data"]["path_rel"])) as source,
            ):
                grid_valid = (
                    dst.crs == source.crs
                    and dst.transform == source.transform
                    and (dst.width, dst.height) == (source.width, source.height)
                )
                for _, window in dst.block_windows(1):
                    actual, expected = (
                        dst.read(window=window),
                        source.read([1, 5], window=window),
                    )
                    mismatches += int(np.count_nonzero(actual != expected))
                    pixels += actual.size
                descriptions_valid = dst.descriptions == (
                    source.descriptions[0] or "Band 1",
                    source.descriptions[4] or "Band 5",
                )
            details.update(
                grid_matches_source=grid_valid,
                band_descriptions_valid=descriptions_valid,
                compared_band_values=pixels,
                mismatches=mismatches,
            )
            report["jobs"]["stack"]["output"] = details
            assert (
                details["valid"]
                and details["count"] == 2
                and grid_valid
                and descriptions_valid
                and mismatches == 0
            ), details

        attempt("reproject", reproject)
        attempt("plot_split", plot_split)
        attempt("stack", stack_bands)
        report["source_cogs_unchanged"] = all(
            digest(path) == checksum for path, checksum in fingerprints.items()
        )
        if not report["source_cogs_unchanged"]:
            report["issues"].append("Original imported COG hash changed")
        request("POST", "/workspace/close")
    report["status"] = "failed" if report["issues"] else "passed"
    report["finished_at"] = datetime.now(UTC).isoformat()
    write_report()
    print(
        json.dumps(
            {
                "status": report["status"],
                "report": str(run / "report.json"),
                "issues": report["issues"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    if report["issues"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
