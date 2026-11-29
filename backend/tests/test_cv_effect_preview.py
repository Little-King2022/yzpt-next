"""Inline validation and evaluation visual prediction previews, caching and sample paging."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import onnx
from onnx import TensorProto, helper
from test_modelops import mask_dataset, wait_cv_job
from test_modelops import workshop as modelops_client

workshop = modelops_client


def _tiny_semantic_onnx(path: Path, size: int = 32) -> str:
    """Create a valid 2-class semantic segmentation ONNX graph (1, 3, S, S) -> (1, 2, S, S)."""
    import hashlib

    inp = helper.make_tensor_value_info("images", TensorProto.FLOAT, [1, 3, size, size])
    out = helper.make_tensor_value_info("logits", TensorProto.FLOAT, [1, 2, size, size])
    starts_bg = helper.make_tensor("s0", TensorProto.INT64, [1], [0])
    ends_bg = helper.make_tensor("e0", TensorProto.INT64, [1], [1])
    starts_fg = helper.make_tensor("s1", TensorProto.INT64, [1], [1])
    ends_fg = helper.make_tensor("e1", TensorProto.INT64, [1], [2])
    axes = helper.make_tensor("ax", TensorProto.INT64, [1], [1])
    nodes = [
        helper.make_node("Slice", ["images", "s0", "e0", "ax"], ["bg"]),
        helper.make_node("Slice", ["images", "s1", "e1", "ax"], ["fg"]),
        helper.make_node("Concat", ["bg", "fg"], ["logits"], axis=1),
    ]
    graph = helper.make_graph(
        nodes, "tiny_semseg", [inp], [out], [starts_bg, ends_bg, starts_fg, ends_fg, axes]
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 8
    path.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_training_and_evaluation_effect_previews_enforce_isolation_paging_and_cache(
    workshop, tmp_path, monkeypatch
):
    source = mask_dataset(tmp_path / "水稻穗 掩膜", groups=8)
    workshop.app.state.access.grant_source(source)
    task = workshop.post(
        "/api/v1/cv/tasks",
        json={"name": "水稻穗分割", "task_type": "semantic_segmentation", "classes": ["穗"]},
    ).json()

    imp = workshop.post(
        "/api/v1/cv/datasets:import",
        json={
            "task_id": task["id"],
            "path": str(source),
            "name": "穗掩膜",
            "data_format": "mask_folder",
            "group_by": "pattern",
            "group_pattern": r"(?:^|/)(DJI_\d{14}_\d{4})_",
        },
    )
    assert imp.is_success, imp.text
    job = wait_cv_job(workshop, imp.json()["id"])
    assert job["state"] == "succeeded", job
    dataset_id = job["params"]["dataset_id"]

    snap = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": dataset_id}).json()
    split = workshop.post(
        "/api/v1/cv/splits",
        json={"snapshot_id": snap["id"], "strategy": "grouped", "ratios": [0.5, 0.25, 0.25], "seed": 7},
    ).json()

    ws = workshop.app.state.modelops_workspace
    root = ws.require()
    split_doc = json.loads((root / split["data"]["path_rel"]).read_text("utf-8"))
    val_ids = [img_id for img_id, subset in split_doc["assignment"].items() if subset == "val"]
    test_ids = [img_id for img_id, subset in split_doc["assignment"].items() if subset == "test"]
    assert len(val_ids) >= 2 and len(test_ids) >= 2

    run_id = "run_preview_01"
    run_rel = f"runs/{run_id}"
    ws.add(
        "cv_training_run",
        {
            "name": "segformer-mit-b0 10e",
            "job_id": None,
            "job_ids": [],
            "split_id": split["id"],
            "snapshot_id": snap["id"],
            "family": "segformer",
            "base_repo": "nvidia/mit-b0",
            "base_file": "pytorch_model.bin",
            "recipe": {"family": "segformer", "epochs": 10, "imgsz": 32, "batch": 2},
            "run_rel": run_rel,
            "completed": False,
        },
        task["id"],
        run_id,
    )

    # 1. Live manifest written during training excludes test image IDs and supports offset paging.
    preview_dir = root / run_rel / "previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    pred_mask = np.zeros((48, 64), dtype=np.uint8)
    pred_mask[6:16, 6:18] = 1
    ok, encoded = cv2.imencode(".png", pred_mask)
    assert ok
    for vid in val_ids:
        (preview_dir / f"{vid}.png").write_bytes(encoded.tobytes())
    (preview_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "yzpt.cv.previews/1",
                "epoch": 4,
                "source": "live",
                "task_type": "semantic_segmentation",
                "samples": [
                    *[
                        {"image_id": vid, "iou": 0.88, "truth_coverage": 12.5, "predicted_coverage": 12.1}
                        for vid in val_ids
                    ],
                    {"image_id": test_ids[0], "iou": 0.99, "truth_coverage": 10.0, "predicted_coverage": 10.0},
                ],
            }
        ),
        encoding="utf-8",
    )

    resp = workshop.get(f"/api/v1/cv/training/{run_id}/previews?offset=0&limit=1")
    assert resp.is_success, resp.text
    body = resp.json()
    assert body["subset"] == "val"
    assert body["total"] == len(val_ids)
    assert [s["image_id"] for s in body["samples"]] == [val_ids[0]]

    resp_next = workshop.get(f"/api/v1/cv/training/{run_id}/previews?offset=1&limit=1")
    assert [s["image_id"] for s in resp_next.json()["samples"]] == [val_ids[1]]

    for mode in ("prediction", "truth", "raw"):
        img_resp = workshop.get(f"/api/v1/cv/training/{run_id}/previews/{val_ids[0]}.jpg?mode={mode}&v=live-4")
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"] == "image/jpeg"
        assert "max-age=3600" in img_resp.headers["cache-control"]
        assert len(img_resp.content) > 100

    etag = workshop.get(f"/api/v1/cv/training/{run_id}/previews/{val_ids[0]}.jpg").headers["etag"]
    cached = workshop.get(
        f"/api/v1/cv/training/{run_id}/previews/{val_ids[0]}.jpg", headers={"If-None-Match": etag}
    )
    assert cached.status_code == 304

    forbidden = workshop.get(f"/api/v1/cv/training/{run_id}/previews/{test_ids[0]}.jpg")
    assert forbidden.status_code == 403

    # 2. Completed candidate + evaluation ONNX caching: never re-runs inference on cached samples.
    (preview_dir / "manifest.json").unlink()
    cand_id = "cand_preview_01"
    onnx_rel = f"candidates/{cand_id}/model.onnx"
    digest = _tiny_semantic_onnx(root / onnx_rel, size=32)
    ws.add(
        "cv_candidate",
        {
            "id": cand_id,
            "training_run_id": run_id,
            "split_id": split["id"],
            "snapshot_id": snap["id"],
            "family": "segformer",
            "task_type": "semantic_segmentation",
            "classes": ["穗"],
            "onnx_rel": onnx_rel,
            "onnx_sha256": digest,
            "input_size": [32, 32],
            "completed_epoch": 10,
            "preprocessing": {
                "type": "resize",
                "size": 32,
                "mean": [0.0, 0.0, 0.0],
                "std": [1.0, 1.0, 1.0],
            },
        },
        task["id"],
        cand_id,
    )
    page1 = workshop.get(f"/api/v1/cv/training/{run_id}/previews?offset=0&limit=1").json()
    page2 = workshop.get(f"/api/v1/cv/training/{run_id}/previews?offset=1&limit=1").json()
    assert page1["source"] == "onnx"
    assert page1["total"] == len(val_ids)
    assert page1["samples"][0]["image_id"] != page2["samples"][0]["image_id"]

    # After caching, full-res dialog images and repeat fetches must not invoke ONNX session again.
    from app.cv import effect_preview

    def _forbid_onnx(*_args, **_kwargs):
        raise AssertionError("ONNX session should not be called for already-cached predictions")

    monkeypatch.setattr(effect_preview, "_cached_onnx_session", _forbid_onnx)
    repeat = workshop.get(f"/api/v1/cv/training/{run_id}/previews?offset=0&limit=1")
    assert repeat.status_code == 200
    full_pred = workshop.get(
        f"/api/v1/cv/training/{run_id}/previews/{page1['samples'][0]['image_id']}.jpg?mode=prediction&full=true"
    )
    full_truth = workshop.get(
        f"/api/v1/cv/training/{run_id}/previews/{page1['samples'][0]['image_id']}.jpg?mode=truth&full=true"
    )
    assert full_pred.status_code == 200 and full_truth.status_code == 200
    assert (preview_dir / "rendered").is_dir()
    assert len(list((preview_dir / "rendered").glob("*.jpg"))) >= 3
