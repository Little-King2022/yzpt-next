"""Replay one real phenotyping Job in a disposable workspace and hash its results."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import sqlite3
import statistics
import sys
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--implementation-root", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--source-workspace", type=Path, required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    args.workdir = args.workdir.resolve()
    sys.path.insert(0, str(args.implementation_root.resolve() / "backend"))
    import rasterio
    from app.core import Settings
    from app.db import Workspace
    from app.jobs import Events, Jobs
    from app.phenotyping import file_hash, signature

    with sqlite3.connect(args.snapshot.resolve().as_uri() + "?mode=ro", uri=True) as database:
        original = json.loads(database.execute("SELECT data FROM entity WHERE id=? AND kind='job'",
                                               (args.job_id,)).fetchone()[0])
    assert original["type"] == "phenotyping" and original["state"] == "succeeded"
    params = original["params"]
    assert "panicle_count" not in params["algorithms"] and "plant_height" not in params["algorithms"], (
        "This replay currently supports only image-derived RGB/multispectral jobs")
    relative = Path(params["_input"]["path_rel"])
    assert not relative.is_absolute() and ".." not in relative.parts
    source = args.source_workspace / relative
    args.workdir.mkdir(parents=True, exist_ok=False)
    workspace = Workspace(Settings(args.workdir / "settings"))
    workspace.create(args.workdir / "中文 作业", {"name": "Real Job replay", "region_code": "320682"})
    target = workspace.require() / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    source_digest = file_hash(source)
    assert source_digest == file_hash(target)
    params = params | {"_input": params["_input"] | {"file_signature": signature(target)}}
    events = Events()
    events.attach(workspace)
    jobs = Jobs(workspace, events)
    results = []
    try:
        for _ in range(args.repeats):
            started = time.perf_counter()
            submitted = jobs.submit("phenotyping", original["title"], params)
            control = jobs.active[submitted["id"]]
            control["thread"].join(timeout=600)
            elapsed = (time.perf_counter() - started) * 1000
            assert not control["thread"].is_alive(), "Job exceeded ten minutes"
            job = workspace.get("job", submitted["id"])["data"]
            assert job["state"] == "succeeded", {key: job.get(key) for key in (
                "state", "error_code", "message", "error_detail")}
            measurements = [{key: value for key, value in row.items() if key not in {
                "id", "job_id", "algorithm_run_id", "created_at",
            }} for row in job["result"]["measurements"]]
            numeric_hash = hashlib.sha256(json.dumps(
                measurements, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode()).hexdigest()
            rasters = []
            for dataset in job["result"]["datasets"]:
                digest = hashlib.sha256()
                raster_path = workspace.require() / dataset["path_rel"]
                with rasterio.open(raster_path) as raster:
                    for _, window in raster.block_windows(1):
                        digest.update(raster.read(window=window).tobytes())
                    rasters.append({"shape": [raster.count, raster.height, raster.width],
                                    "crs": str(raster.crs), "transform": list(raster.transform),
                                    "pixel_sha256": digest.hexdigest(),
                                    "file_sha256": file_hash(raster_path),
                                    "file_bytes": raster_path.stat().st_size,
                                    "overviews": raster.overviews(1)})
            with workspace.engine.connect() as connection:
                progress = connection.exec_driver_sql(
                    "SELECT count(*), sum(length(data)) FROM run_event "
                    "WHERE json_extract(data, '$.job_id')=? AND json_extract(data,'$.type')='job.updated'",
                    (submitted["id"],),
                ).one()
            results.append({"elapsed_ms": elapsed, "measurement_count": len(measurements),
                            "measurement_sha256": numeric_hash, "rasters": rasters,
                            "progress_events": progress[0], "progress_json_chars": progress[1]})
            print(json.dumps(results[-1], ensure_ascii=False), flush=True)
    finally:
        jobs.shutdown()
        workspace.close()
    assert file_hash(source) == source_digest
    output = {"platform": platform.platform(), "implementation_root": str(args.implementation_root),
              "source_job_id": args.job_id, "source_sha256": source_digest,
              "source_bytes": source.stat().st_size, "plot_count": len(params["_plots"]["features"]),
              "algorithms": params["algorithms"], "median_ms": statistics.median(row["elapsed_ms"] for row in results),
              "cache_condition": "Actual spawn worker, disk IO and publication; OS cache not flushed",
              "results": results}
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
