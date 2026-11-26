"""Opt-in field-mask validation and live cancellation of the SAM 3 workshop Job."""

from __future__ import annotations

import csv
import json
import os
import random
import shutil
import subprocess
import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import psutil
import pytest
from PIL import Image
from test_cv_annotations import CV, _base, _ok
from test_modelops import create_task, imported, wait_cv_job
from test_modelops import workshop as workshop

from app.cv import annotations, dataset, hub, runtime
from app.cv.annotation_jobs import SAM3_FILES, SAM3_WEIGHTS

SAMPLE_SEED = 20261126
EXPLORATORY_SEED = 20261127
SAMPLE_PER_GROUP = 10
PROMPTS = ["rice panicle", "panicle"]
MODEL_REVISION = "96f3e1b404ba14f2cfac60ee6ae87c269a7b7923"


def _sample(root: Path, *, exploratory: bool) -> list[dict]:
    groups = defaultdict(list)
    with (root / "test.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["source"] == "uploaded_tiles_20261103":
                groups[row["group"]].append(row)
    assert len(groups) == 2 and all(len(group) >= SAMPLE_PER_GROUP for group in groups.values())
    def select(seed: int, exclude: set[str]) -> list[dict]:
        rng = random.Random(seed)
        return [
            row
            for key in sorted(groups)
            for row in rng.sample(
                sorted((row for row in groups[key] if row["image"] not in exclude),
                       key=lambda row: row["image"]), SAMPLE_PER_GROUP,
            )
        ]

    original = select(SAMPLE_SEED, set())
    if not exploratory:
        return original
    previous = {row["image"] for row in original}
    selected = select(EXPLORATORY_SEED, previous)
    assert len(selected) == 20 and previous.isdisjoint(row["image"] for row in selected)
    return selected


def _gpu_pids() -> set[int]:
    output = subprocess.check_output(
        ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader,nounits"], text=True
    )
    return {int(line.strip()) for line in output.splitlines() if line.strip().isdigit()}


def _cancel_during_inference(client, base, request, ws, annotation_dir):
    original_history = _ok(client.get(base + "/revisions"))
    original_files = {
        path.name: dataset.file_digest(path) for path in annotation_dir.glob("*.json")
    }
    submitted = _ok(client.post(base + "/sam3", json=request))
    identifier = submitted["id"]
    stage = ws.require() / "cache" / identifier
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        job = next(job for job in _ok(client.get(CV + "/jobs")) if job["id"] == identifier)
        assert job["state"] in {"queued", "running"}, job
        if job["message"].startswith("SAM 3 标注") and job["progress"] >= 0.23 + 0.69 * 0.25:
            break
        time.sleep(0.05)
    else:
        pytest.fail("SAM 3 did not reach the cancellation point")
    completed, total = map(int, job["message"].rsplit(" ", 1)[1].split("/"))
    assert 0 < completed < total
    record = json.loads((stage / "sam3" / "process.json").read_text("utf-8"))
    runner = psutil.Process(record["pid"])
    assert runner.create_time() == record["process_created_at"]
    processes = [runner, *runner.children(recursive=True)]
    gpu_pids = _gpu_pids() & {process.pid for process in processes}
    assert gpu_pids, "The runner tree did not appear on the GPU during inference"
    started = time.monotonic()
    _ok(client.post(f"{CV}/jobs/{identifier}:cancel"))
    cancelled = wait_cv_job(client, identifier, timeout=20)
    elapsed = time.monotonic() - started
    assert cancelled["state"] == "cancelled" and cancelled["result"] is None, cancelled
    assert elapsed < 5
    assert all(not process.is_running() for process in processes)
    assert not (gpu_pids & _gpu_pids())
    assert _ok(client.get(base + "/revisions")) == original_history
    assert {
        path.name: dataset.file_digest(path) for path in annotation_dir.glob("*.json")
    } == original_files
    assert not stage.exists()
    return {
        "completed_images_at_cancel": completed,
        "cancel_to_cleanup_seconds": elapsed,
        "runner_pids": [process.pid for process in processes],
        "gpu_pids": sorted(gpu_pids),
        "published_revisions": 0,
    }


def _measure(ws, dataset_id: str, truth: dict[str, dict], root: Path):
    record, index = annotations.records(ws, dataset_id)
    revision = annotations.read_revision(ws, annotations.entry(index))
    rows = []
    for image in annotations.manifest(ws, record)["images"]:
        source = truth[Path(image["file"]).name]
        with Image.open(root / source["mask"]) as mask:
            actual = np.asarray(mask.convert("L")) >= 128
        item = annotations.image_item(revision, image["id"])
        predicted = dataset.semantic_label_map(ws.require(), image | item) > 0
        assert predicted.shape == actual.shape and actual.any()
        _, components = cv2.connectedComponents(actual.astype(np.uint8))
        rows.append(
            {
                "file": Path(image["file"]).name,
                "group": source["group"],
                "width": image["width"],
                "height": image["height"],
                "proposals": len(item.get("objects", [])),
                "truth_components": int(components.max()),
                "predicted_pixels": int(predicted.sum()),
                "truth_pixels": int(actual.sum()),
                "intersection": int((predicted & actual).sum()),
                "union": int((predicted | actual).sum()),
            }
        )
    return rows, revision["sam3"]["image_seconds"]


@pytest.mark.skipif(
    not os.getenv("YZPT_P3_RICE_SOURCE"), reason="Opt-in real rice UAV and CUDA validation"
)
@pytest.mark.parametrize("exploratory", [False, True], ids=["mid_job_cancel", "exploratory"])
def test_real_rice_panicles(workshop, tmp_path, monkeypatch, exploratory):
    root = Path(os.environ["YZPT_P3_RICE_SOURCE"]).resolve(strict=True)
    monkeypatch.delenv("YZPT_CV_RUNTIME")
    settings = workshop.app.state.modelops_workspace.settings
    monkeypatch.setenv("YZPT_CONFIG", str(settings.directory))
    device = runtime.require_installed()
    assert device.cuda_available, device
    if model_dir := os.getenv("YZPT_P3_SAM_CACHE"):
        # Reuse the already verified ModelScope files in an isolated cache. The Hub still verifies hashes.
        snapshot = (
            hub.cache_directory(settings) / "modelscope/facebook/sam3/snapshots" / MODEL_REVISION
        )
        snapshot.mkdir(parents=True)
        for filename in (SAM3_WEIGHTS, *SAM3_FILES):
            os.link(Path(model_dir) / filename, snapshot / filename)
        hub.update_hub_settings(settings, hub.HubSettingsUpdate(source="modelscope"))

    prepared = tmp_path / "水稻 只含原图" / "images"
    prepared.mkdir(parents=True)
    truth = {}
    for row in _sample(root, exploratory=exploratory):
        source = root / row["image"]
        assert source.name not in truth
        truth[source.name] = row
        shutil.copyfile(source, prepared / source.name)
    task = create_task(workshop, task_type="semantic_segmentation", classes=("水稻穗",))
    _ok(
        workshop.put(
            f"{CV}/tasks/{task['id']}/annotation-spec",
            json={
                "classes": [{
                    "name": "水稻穗", "description": "水稻穗",
                    "prompt": PROMPTS[0], "alternative_prompts": PROMPTS[1:],
                }],
                "geometry": "mask",
            },
        )
    )
    record = imported(
        workshop,
        task,
        prepared.parent,
        data_format="unlabeled",
        group_by="pattern",
        group_pattern=r"(DJI_\d{14}_\d{4})",
    )
    base = _base(record)
    ws = workshop.app.state.modelops_workspace
    _, index = annotations.records(ws, record["id"])
    annotation_dir = ws.require() / "annotations" / index["id"]
    request = {
        "approved": True,
        "base_revision": 1,
        "confidence": 0.3 if exploratory else 0.5,
        "mask_threshold": 0.5,
        "sample": {"limit": len(truth), "seed": EXPLORATORY_SEED if exploratory else SAMPLE_SEED},
    }
    cancellation = None
    if not exploratory:
        cancellation = _cancel_during_inference(workshop, base, request, ws, annotation_dir)
        print("P3_RICE_CANCEL", json.dumps(cancellation), flush=True)
    started = time.monotonic()
    rerun = _ok(workshop.post(base + "/sam3", json=request))
    completed = wait_cv_job(workshop, rerun["id"], timeout=180)
    job_seconds = time.monotonic() - started
    assert completed["state"] == "succeeded", completed
    summary = completed["result"]["summary"]
    assert summary["processed_images"] == len(truth) and summary["annotation_revision"] == 2
    assert len(_ok(workshop.get(base + "/revisions"))["revisions"]) == 2

    rows, image_seconds = _measure(ws, record["id"], truth, root)
    assert len(rows) == len(image_seconds) == len(truth)
    assert summary["proposals"] == sum(row["proposals"] for row in rows)
    pixels = sum(row["width"] * row["height"] for row in rows)
    report = {
        "prompts": PROMPTS,
        "exploratory": exploratory,
        "sample_seed": request["sample"]["seed"],
        "overlap_with_original_sample": 0 if exploratory else len(truth),
        "thresholds": [request["confidence"], request["mask_threshold"]],
        "job": summary,
        "job_seconds": job_seconds,
        "device": device.devices[0].name,
        "positive_prediction_images": sum(row["proposals"] > 0 for row in rows),
        "truth_connected_components": sum(row["truth_components"] for row in rows),
        "mean_iou": float(np.mean([row["intersection"] / row["union"] for row in rows])),
        "micro_iou": sum(row["intersection"] for row in rows) / sum(row["union"] for row in rows),
        "predicted_coverage": sum(row["predicted_pixels"] for row in rows) / pixels,
        "truth_coverage": sum(row["truth_pixels"] for row in rows) / pixels,
        "cancellation": cancellation,
        "tiles": [
            row | {"seconds": seconds} for row, seconds in zip(rows, image_seconds, strict=True)
        ],
    }
    if destination := os.getenv("YZPT_P3_RICE_REPORT"):
        Path(destination).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8"
        )
    print(
        "P3_RICE",
        json.dumps({key: value for key, value in report.items() if key != "tiles"}),
        flush=True,
    )
