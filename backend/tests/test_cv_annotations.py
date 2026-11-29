"""Workshop annotation tests, including an opt-in end-to-end run on real GWHD images."""

from __future__ import annotations

import io
import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_cv_data_sources import project as project
from test_modelops import create_task, imported, mask_dataset, wait_cv_job, yolo_dataset
from test_modelops import workshop as workshop

from app.cv import annotation_checks, annotations
from app.cv.annotation_schemas import AnnotationClass, SamplingRequest

CV = "/api/v1/cv"


def test_sam_prompt_is_independent_of_the_class_name():
    inherited = AnnotationClass(name="水稻穗", description="  rice   panicle  ")
    assert inherited.prompt == "rice panicle"
    explicit = AnnotationClass(
        name="水稻穗", description="水稻穗",
        prompt="  rice   panicle  ", alternative_prompts=["panicle", "Panicle", "Rice panicle"],
    )
    assert explicit.prompt == "rice panicle"
    assert explicit.alternative_prompts == ["panicle"]
    assert AnnotationClass(name="水稻穗", description="水稻穗").prompt is None
    with pytest.raises(ValueError, match="英文名词短语"):
        AnnotationClass(name="水稻穗", prompt="水稻穗, rice panicle")


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def _spec(client, task, geometry="box"):
    return _ok(
        client.put(
            f"{CV}/tasks/{task['id']}/annotation-spec",
            json={
                "classes": [
                    {
                        "name": task["classes"][0],
                        "description": "Mature wheat ear",
                        "examples": ["穗尖清晰"],
                        "target_count": 100,
                    }
                ],
                "geometry": geometry,
                "tile_size": 640,
                "gsd": 0.005,
            },
        )
    )


def _base(dataset):
    return f"{CV}/datasets/{dataset['id']}/annotation"


def test_stratified_sampling_is_stable_and_visits_all_groups():
    images = [
        {"id": f"{group}{index}", "groups": {"flight": group}}
        for group in "ABC"
        for index in range(5)
    ]
    request = SamplingRequest(group_key="flight", limit=5, seed=17)
    picked = annotations.stratified(images, request)
    assert len(picked) == 5
    assert {row["groups"]["flight"] for row in picked[:3]} == {"A", "B", "C"}
    assert picked == annotations.stratified(list(reversed(images)), request)


def test_geometry_checks_report_all_expected_categories():
    image = {"id": "i1", "width": 60, "height": 60}
    boxes = [
        {"id": "a", "bbox": [0, 0, 20, 20], "class_id": 0},
        {"id": "b", "bbox": [0, 0, 20, 20], "class_id": 0},
        {"id": "c", "bbox": [0, 0, 20, 20], "class_id": 1},
        {"id": "d", "bbox": [-1, 50, 1, 1], "class_id": 0},
        {"id": "e", "polygon": [[30, 30], [40, 40], [30, 40], [40, 30]], "class_id": 0},
        {"id": "f", "bbox": [50, 50, 0, 0], "class_id": 0},
    ]
    rows = [row | {"source": "import", "review": "accepted"} for row in boxes]
    issues = list(
        annotation_checks.check_image(image, {"objects": rows}, annotations.CHECK_DEFAULTS)
    )
    assert {issue["code"] for issue in issues} == {
        "out_of_bounds",
        "invalid_polygon",
        "invalid_box",
        "tiny",
        "duplicate",
        "class_inconsistency",
    }
    misses = list(
        annotation_checks.disagreement(
            image,
            {"objects": rows[:2]},
            [
                {"bbox": [0, 0, 20, 20], "class_id": 0, "score": 0.9},
                {"bbox": [35, 35, 10, 10], "class_id": 0, "score": 0.8},
            ],
            0.35,
        )
    )
    assert [row["code"] for row in misses] == ["model_miss", "model_false_positive"]


def test_review_revision_conflict_and_immutable_snapshot(workshop, tmp_path):
    task = create_task(workshop)
    spec = _spec(workshop, task)
    assert spec["tile_size"] == 640
    assert _spec(workshop, task)["id"] == spec["id"]
    source = yolo_dataset(tmp_path / "中文 影像", plots=("A", "B", "C"), tiles=1)
    label = source / "labels" / "plotA_0.txt"
    label.write_text(
        label.read_text("utf-8") + label.read_text("utf-8").splitlines()[0] + "\n", "utf-8"
    )
    dataset = imported(workshop, task, source)
    base = _base(dataset)
    key = {"Idempotency-Key": "p3-quality-check"}
    body = {"base_revision": 1}
    check = _ok(workshop.post(base + "/check", json=body, headers=key))
    completed = wait_cv_job(workshop, check["id"])
    assert completed["state"] == "succeeded", completed
    assert _ok(workshop.post(base + "/check", json=body, headers=key))["id"] == check["id"]
    queue = _ok(workshop.get(base + "/queue"))
    assert queue["revision"] == 2 and queue["total"] == 1
    assert queue["counts"] == {"duplicate": 1}
    duplicate = queue["issues"][0]
    assert duplicate["code"] == "duplicate" and duplicate["file"]
    filtered = _ok(workshop.get(base + "/queue", params={"code": "duplicate"}))
    assert filtered["total"] == 1 and filtered["counts"] == {"duplicate": 1}
    empty_filtered = _ok(workshop.get(base + "/queue", params={"code": "tiny"}))
    assert empty_filtered["total"] == 0 and empty_filtered["counts"] == {"duplicate": 1}
    image_id = duplicate["image_id"]
    blocked = workshop.post(
        CV + "/snapshots", json={"dataset_id": dataset["id"], "annotation_revision": 2}
    )
    assert blocked.status_code == 409 and blocked.json()["code"] == "cv_annotation_review_required"
    frame = _ok(workshop.get(f"{base}/images/{image_id}"))
    assert sum(obj["review"] == "flagged" for obj in frame["objects"]) == 2
    edits = {
        "base_revision": 2,
        "image_id": image_id,
        "edits": [
            {"id": duplicate["object_ids"][0], "review": "corrected", "bbox": [5, 5, 23, 15]},
            {"id": duplicate["object_ids"][1], "review": "rejected"},
        ],
    }
    saved = _ok(workshop.post(base + "/revisions", json=edits))
    assert saved["revision"] == 3 and saved["parent_revision"] == 2
    assert workshop.post(base + "/revisions", json=edits).json()["code"] == "cv_annotation_conflict"
    history = _ok(workshop.put(base + "/accepted-revision", json={"revision": 3}))
    assert [row["revision"] for row in history["revisions"]] == [1, 2, 3]
    assert history["revisions"][2]["parent_sha256"] == history["revisions"][1]["sha256"]
    assert _ok(workshop.get(base + "/revisions/3/diff"))["rejected"] == 1
    snap = _ok(workshop.post(CV + "/snapshots", json={"dataset_id": dataset["id"]}))
    assert snap["data"]["annotation_revision"] == 3
    assert snap["data"]["object_count"] == 6
    originals = _ok(workshop.get(f"{base}/images/{image_id}", params={"revision": 1}))
    assert [row["review"] for row in originals["objects"]] == ["accepted"] * 3
    preview = workshop.get(frame["image_url"])
    assert preview.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(preview.content)).size == (64, 48)


def test_explicit_unlabelled_import_cannot_freeze_unreviewed_negatives(workshop, tmp_path):
    task = create_task(workshop)
    _spec(workshop, task)
    source = yolo_dataset(tmp_path / "待标注 图像", plots=("A", "B", "C"), tiles=1)
    workshop.app.state.access.grant(str(source))
    inspected = _ok(
        workshop.post(
            CV + "/datasets:inspect",
            json={
                "path": str(source),
                "task_id": task["id"],
                "for_annotation": True,
            },
        )
    )
    assert inspected["detected_format"] == "unlabeled" and inspected["annotation_file_count"] == 0
    dataset = imported(workshop, task, source, data_format="unlabeled")
    base = _base(dataset)
    images = _ok(workshop.get(base + "/sampling"))["samples"]
    assert len(images) == 3
    blocked = workshop.post(CV + "/snapshots", json={"dataset_id": dataset["id"]})
    assert blocked.status_code == 409 and blocked.json()["code"] == "cv_no_annotations"
    missing_approval = workshop.post(base + "/sam3", json={"base_revision": 1})
    assert missing_approval.json()["code"] == "cv_sam3_approval_required"
    _ok(
        workshop.post(
            base + "/revisions",
            json={
                "base_revision": 1,
                "image_id": images[0]["id"],
                "edits": [{"review": "corrected", "class_id": 0, "bbox": [3, 5, 15, 10]}],
            },
        )
    )
    _ok(
        workshop.post(
            base + "/revisions",
            json={"base_revision": 2, "image_id": images[1]["id"], "reviewed_empty": True},
        )
    )
    snap = _ok(
        workshop.post(
            CV + "/snapshots", json={"dataset_id": dataset["id"], "annotation_revision": 3}
        )
    )
    assert snap["data"]["image_count"] == 2 and snap["data"]["object_count"] == 1


def test_first_review_adopts_spec_classes_for_unlabelled_project_crops(workshop, project):
    path, selection, _run_ids, _raster_sha = project
    workshop.app.state.access.grant_source(str(path))
    task = create_task(workshop, "instance_segmentation", ())
    job = _ok(workshop.post(CV + "/datasets:import", json={
        "task_id": task["id"], "path": str(path), "name": "观测 小区裁剪", "project": selection,
    }))
    assert wait_cv_job(workshop, job["id"])["state"] == "succeeded"
    dataset = _ok(workshop.get(f"{CV}/tasks/{task['id']}"))["datasets"][0]
    base = _base(dataset)
    images = _ok(workshop.get(base + "/sampling"))["samples"]
    image_id = images[0]["id"]
    frame = f"{base}/images/{image_id}"
    assert _ok(workshop.get(frame))["classes"] == []
    review = {
        "base_revision": 1, "image_id": image_id,
        "edits": [{"review": "corrected", "class_id": 0, "polygon": [[1, 1], [6, 1], [6, 6]]}],
    }
    endpoint = base + "/revisions"
    assert workshop.post(endpoint, json=review).json()["code"] == "cv_annotation_spec_required"
    spec = f"{CV}/tasks/{task['id']}/annotation-spec"
    _ok(workshop.put(spec, json={"geometry": "polygon", "classes": [{"name": "穗"}]}))
    stale = workshop.post(endpoint, json=review | {"expected_classes": ["叶"]})
    assert stale.status_code == 409 and stale.json()["code"] == "cv_class_mismatch"
    saved = _ok(workshop.post(endpoint, json=review | {"expected_classes": ["穗"]}))
    assert (saved["revision"], saved["parent_revision"]) == (2, 1)
    assert _ok(workshop.get(frame, params={"revision": 1}))["classes"] == []
    current = _ok(workshop.get(frame))
    assert current["classes"] == ["穗"] and current["objects"][0]["class_id"] == 0
    assert _ok(workshop.get(f"{CV}/tasks/{task['id']}"))["datasets"][0]["data"]["classes"] == ["穗"]
    snapshot = _ok(workshop.post(CV + "/snapshots", json={"dataset_id": dataset["id"]}))
    assert snapshot["data"]["classes"] == ["穗"] and snapshot["data"]["image_count"] == 1
    _ok(workshop.put(spec, json={"geometry": "polygon", "classes": [{"name": "叶"}]}))
    conflict = workshop.post(endpoint, json=review | {"base_revision": 2})
    assert conflict.status_code == 409 and conflict.json()["code"] == "cv_class_mismatch"
    assert "穗" in conflict.json()["title"] and "叶" in conflict.json()["title"]


def test_gated_hub_head_maps_unauthorized_without_download(monkeypatch, tmp_path):
    from httpx import Request, Response
    from huggingface_hub.errors import GatedRepoError

    from app.core import Settings, UserError
    from app.cv import annotation_jobs

    def denied(url, *, token, timeout):
        assert token is False
        assert "/facebook/sam3/resolve/" in url
        response = Response(401, request=Request("HEAD", url))
        raise GatedRepoError("private gate", response=response)

    monkeypatch.setattr("huggingface_hub.get_hf_file_metadata", denied)
    with pytest.raises(UserError, match="未授权访问") as error:
        annotation_jobs.sam_access(Settings(tmp_path))
    assert error.value.code == "hub_gated"


def test_reviewed_semantic_mask_retains_exact_unedited_pixels(workshop, tmp_path):
    from app.cv.dataset import semantic_label_map

    task = create_task(workshop, task_type="semantic_segmentation")
    _spec(workshop, task, geometry="mask")
    source = mask_dataset(tmp_path / "语义 标注", groups=1)
    original = np.zeros((48, 64), dtype=np.uint8)
    original[5:15, 5:18] = 255
    original[8:11, 8:10] = 0
    original[24:40, 35:55] = 255
    Image.fromarray(original).save(next((source / "train" / "masks").glob("*.png")))
    dataset = imported(workshop, task, source)
    base = _base(dataset)
    image_id = _ok(workshop.get(base + "/sampling"))["samples"][0]["id"]
    frame = _ok(workshop.get(f"{base}/images/{image_id}"))
    picked = next(row for row in frame["objects"] if row["bbox"][0] == 5)
    ws = workshop.app.state.modelops_workspace
    manifest = annotations.manifest(ws, ws.get("cv_dataset", dataset["id"]))
    image = manifest["images"][0]
    for parent, review in ((1, "rejected"), (2, "accepted")):
        _ok(
            workshop.post(
                base + "/revisions",
                json={
                    "base_revision": parent,
                    "image_id": image_id,
                    "edits": [{"id": picked["id"], "review": review}],
                },
            )
        )
        _, index = annotations.records(ws, dataset["id"])
        revision = annotations.read_revision(ws, annotations.entry(index))
        pixels = semantic_label_map(ws.require(), image | revision["items"][0])
        expected = (original > 0).astype(np.uint8)
        if review == "rejected":
            expected[:20] = 0
        np.testing.assert_array_equal(pixels, expected)


@pytest.mark.skipif(
    os.getenv("YZPT_P3_REAL_SMOKE") != "1", reason="Opt-in GWHD and CPU training smoke"
)
def test_real_gwhd_annotation_through_training(workshop, tmp_path, monkeypatch):
    monkeypatch.delenv("YZPT_CV_RUNTIME")
    from app.cv.runtime import require_installed

    assert require_installed().transformers
    repo = Path(__file__).resolve().parents[2]
    original = repo / "resources" / "examples" / "modelops" / "gwhd-wheat-heads" / "dataset"
    source = tmp_path / "真实 麦穗"
    source.mkdir()
    shutil.copyfile(original / "data.yaml", source / "data.yaml")
    for kind, suffix in (("images", ".jpg"), ("labels", ".txt")):
        (source / kind).mkdir()
        for index in range(6):
            name = f"gwhd_{index:05d}{suffix}"
            shutil.copyfile(original / kind / name, source / kind / name)
    task = create_task(workshop, classes=("wheat_head",))
    _spec(workshop, task)
    dataset = imported(workshop, task, source)
    base = _base(dataset)
    gate = workshop.get(CV + "/annotation/sam3/access")
    assert gate.status_code == 403 and gate.json()["code"] == "hub_gated", gate.text
    samples = _ok(workshop.get(base + "/sampling", params={"limit": 4, "seed": 3}))["samples"]
    check = _ok(
        workshop.post(base + "/check", json={"base_revision": 1, "compare_candidate": False})
    )
    checked = wait_cv_job(workshop, check["id"])
    assert checked["state"] == "succeeded", checked
    findings = _ok(workshop.get(base + "/queue", params={"limit": 100}))
    assert findings["total"] <= 100
    revision = checked["result"]["summary"]["annotation_revision"]
    faulty: dict[str, set[str]] = {}
    for issue in findings["issues"]:
        faulty.setdefault(issue["image_id"], set()).update(issue["object_ids"])
    faulty.setdefault(samples[0]["id"], set())
    edited = 0
    for image_id, flagged in faulty.items():
        frame = _ok(workshop.get(f"{base}/images/{image_id}", params={"revision": revision}))
        edits = [{"id": object_id, "review": "rejected"} for object_id in sorted(flagged)]
        if image_id == samples[0]["id"]:
            first = next(
                row for row in frame["objects"] if row["id"] not in flagged and row["bbox"][2] > 2
            )
            x, y, width, height = first["bbox"]
            edits.append(
                {"id": first["id"], "review": "corrected", "bbox": [x + 1, y, width - 1, height]}
            )
        if edits:
            saved = _ok(
                workshop.post(
                    base + "/revisions",
                    json={"base_revision": revision, "image_id": image_id, "edits": edits},
                )
            )
            revision = saved["revision"]
            edited += len(edits)
    _ok(workshop.put(base + "/accepted-revision", json={"revision": revision}))
    snapshot = _ok(
        workshop.post(
            CV + "/snapshots", json={"dataset_id": dataset["id"], "annotation_revision": revision}
        )
    )
    split = _ok(
        workshop.post(
            CV + "/splits", json={"snapshot_id": snapshot["id"], "ratios": [0.5, 0.25, 0.25]}
        )
    )
    train = _ok(
        workshop.post(
            CV + "/training",
            json={
                "split_id": split["id"],
                "epochs": 1,
                "imgsz": 128,
                "batch": 2,
                "workers": 0,
                "device": "cpu",
            },
        )
    )
    trained = wait_cv_job(workshop, train["id"], timeout=210)
    print(
        "P3_REAL_SMOKE",
        json.dumps(
            {
                "imported_images": dataset["data"]["image_count"],
                "imported_objects": dataset["data"]["object_count"],
                "sampled": len(samples),
                "checks": checked["result"]["summary"],
                "edits": edited,
                "revision": revision,
                "snapshot": snapshot["data"],
                "split": split["data"]["counts"],
                "training": trained["state"],
                "training_error": trained.get("error_code"),
                "training_message": trained["message"],
            },
            ensure_ascii=True,
            default=str,
        ),
    )
    assert trained["state"] == "succeeded", trained
    check_candidate = _ok(workshop.post(base + "/check", json={"base_revision": revision}))
    compared = wait_cv_job(workshop, check_candidate["id"])
    assert compared["state"] == "succeeded", compared
    assert compared["result"]["summary"]["compared_images"] == 6 - split["data"]["counts"]["test"]
    print(
        "P3_CANDIDATE_CHECK",
        json.dumps(compared["result"]["summary"], ensure_ascii=True, default=str),
    )


@pytest.mark.skipif(
    os.getenv("YZPT_P3_SAM_SMOKE") != "1", reason="Opt-in gated download and CUDA smoke"
)
def test_real_sam3_prelabels_and_refines_gwhd(workshop, tmp_path, monkeypatch):
    from app.cv.annotation_jobs import SAM3_SHA256
    from app.cv.runtime import require_installed

    monkeypatch.delenv("YZPT_CV_RUNTIME")
    monkeypatch.setenv("YZPT_CONFIG", str(tmp_path / "settings"))
    device = require_installed()
    assert device.cuda_available, device
    repo = Path(__file__).resolve().parents[2]
    original = repo / "resources" / "examples" / "modelops" / "gwhd-wheat-heads" / "dataset"
    source = tmp_path / "SAM 三 麦穗影像"
    source.mkdir()
    for index in range(2):
        name = f"gwhd_{index:05d}.jpg"
        shutil.copyfile(original / "images" / name, source / name)
    task = create_task(workshop, classes=("wheat head",))
    _spec(workshop, task)
    samples = imported(workshop, task, source, data_format="unlabeled")
    base = _base(samples)
    frames = _ok(workshop.get(base + "/sampling", params={"limit": 2}))["samples"]
    example = next(row for row in frames if row["file"] == "gwhd_00000.jpg")
    line = (original / "labels" / "gwhd_00000.txt").read_text("utf-8").splitlines()[0].split()
    x, y, w, h = map(float, line[1:])
    bbox = [
        (x - w / 2) * example["width"],
        (y - h / 2) * example["height"],
        w * example["width"],
        h * example["height"],
    ]
    approved = {"approved": True, "confidence": 0.3, "mask_threshold": 0.5}
    job = _ok(
        workshop.post(
            base + "/sam3",
            json={
                "base_revision": 1,
                "image_ids": [row["id"] for row in frames],
                "exemplars": [{"image_id": example["id"], "class_id": 0, "bbox": bbox}],
            }
            | approved,
        )
    )
    completed = wait_cv_job(workshop, job["id"], timeout=720)
    assert completed["state"] == "succeeded", completed
    summary = completed["result"]["summary"]
    assert summary["processed_images"] == 2 and summary["proposals"] > 0
    counts = {}
    for image in frames:
        frame = _ok(workshop.get(f"{base}/images/{image['id']}"))
        counts[image["file"]] = len(frame["objects"])
        for obj in frame["objects"]:
            assert obj["source"] == "sam3" and obj["review"] == "unreviewed"
            assert 0 <= obj["score"] <= 1 and obj["has_mask"]
    ws = workshop.app.state.modelops_workspace
    _, index = annotations.records(ws, samples["id"])
    revision = annotations.read_revision(ws, annotations.entry(index))
    assert revision["sam3"]["sha256"] == SAM3_SHA256
    print(
        "P3_SAM_PRELABEL",
        json.dumps(summary | {"per_image": counts, "device": device.devices[0].name}),
        flush=True,
    )
    # Refine one real, imported ground-truth box from the verified public label file.
    target = _ok(
        workshop.post(
            base + "/revisions",
            json={
                "base_revision": summary["annotation_revision"],
                "image_id": example["id"],
                "edits": [{"review": "corrected", "class_id": 0, "bbox": bbox}],
            },
        )
    )
    target_image = _ok(workshop.get(f"{base}/images/{example['id']}"))
    # Every detection proposal retains its exact mask. It should not be segmented a second time.
    manual = next(obj for obj in target_image["objects"] if obj["source"] == "human")
    job = _ok(
        workshop.post(
            base + "/sam3",
            json={
                "base_revision": target["revision"],
                "mode": "refine",
                "image_ids": [example["id"]],
            }
            | approved,
        )
    )
    refined = wait_cv_job(workshop, job["id"], timeout=240)
    assert refined["state"] == "succeeded", refined
    result = refined["result"]["summary"]
    assert result["proposals"] == 1
    target_image = _ok(workshop.get(f"{base}/images/{example['id']}"))
    object_version = next(obj for obj in target_image["objects"] if obj["id"] == manual["id"])
    assert object_version["source"] == "sam3" and object_version["review"] == "unreviewed"
    image_mask = workshop.get(object_version["mask_url"])
    assert image_mask.status_code == 200 and image_mask.headers["content-type"] == "image/png"
    print("P3_SAM_REFINE", json.dumps(result | {"score": object_version["score"]}), flush=True)
