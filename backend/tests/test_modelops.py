"""Model workshop (D-70–D-75): scope routing, datasets, snapshots, splits, registry and runner."""

from __future__ import annotations

import io
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api import create_app
from app.core import Settings, UserError
from app.cv import dataset as cv_dataset


def wait_cv_job(client, identifier, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(job for job in client.get("/api/v1/cv/jobs").json() if job["id"] == identifier)
        if (job["state"] in ("succeeded", "failed", "cancelled")
                and identifier not in client.app.state.modelops_jobs.active):
            return job
        time.sleep(0.1)
    raise AssertionError("Job timed out")


@pytest.fixture
def workshop(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_CONFIG", str(tmp_path / "config"))
    monkeypatch.setenv("YZPT_CV_RUNTIME", str(tmp_path / "no-runtime"))
    (tmp_path / "no-examples").mkdir()
    monkeypatch.setenv("YZPT_CV_EXAMPLES", str(tmp_path / "no-examples"))
    app = create_app("test-token", "desktop-test", Settings(tmp_path / "settings"))
    with TestClient(app, headers={"Authorization": "Bearer test-token"}) as session:
        yield session


def picture(path: Path, size=(64, 48), value=0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = np.full((size[1], size[0], 3), value, dtype=np.uint8)
    data[5:20, 5:30] = 255 - value
    Image.fromarray(data).save(path)


def yolo_dataset(root: Path, plots=("A", "B", "C", "D", "E", "F"), tiles=3) -> Path:
    (root / "data.yaml").parent.mkdir(parents=True, exist_ok=True)
    (root / "data.yaml").write_text("path: .\ntrain: images\nnames:\n  0: 麦穗\n", "utf-8")
    for number, plot in enumerate(plots):
        for tile in range(tiles):
            image = root / "images" / f"plot{plot}_{tile}.jpg"
            picture(image, value=number * 20 + tile)
            label = root / "labels" / f"plot{plot}_{tile}.txt"
            label.parent.mkdir(parents=True, exist_ok=True)
            label.write_text("0 0.27 0.26 0.39 0.31\n0 0.5 0.5 0.1 0.1\n", "utf-8")
    return root


def mask_dataset(root: Path, groups=3) -> Path:
    for index in range(groups):
        stem = f"DJI_20250903104509_{index:04d}_000_001"
        picture(root / "train" / "images" / f"{stem}.png")
        mask = np.zeros((48, 64), dtype=np.uint8)
        mask[5:15, 5:18] = 255
        mask[24:40, 35:55] = 255
        path = root / "train" / "masks" / f"{stem}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(mask).save(path)
    return root


def test_coco_cannot_read_images_outside_authorized_source(tmp_path):
    source = tmp_path / "授权目录"
    annotations = source / "annotations"
    annotations.mkdir(parents=True)
    picture(tmp_path / "outside.png")
    (annotations / "instances.json").write_text(json.dumps({
        "images": [{"id": 1, "file_name": "../../outside.png"}],
        "annotations": [{"id": 1, "image_id": 1, "category_id": 1,
                         "bbox": [1, 1, 10, 10], "segmentation": [[1, 1, 11, 1, 11, 11]]}],
        "categories": [{"id": 1, "name": "panicle"}],
    }), "utf-8")
    with pytest.raises(UserError) as error:
        cv_dataset.import_dataset(
            tmp_path / "workshop", source, task_type="instance_segmentation", data_format="coco",
        )
    assert error.value.code == "cv_source_outside_root"


def test_dataset_cannot_follow_link_inside_authorized_source(tmp_path):
    source = tmp_path / "授权目录"
    source.mkdir()
    outside = tmp_path / "outside"
    picture(outside / "a.png")
    link = source / "images"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("当前系统不允许创建目录链接")

    with pytest.raises(UserError) as error:
        cv_dataset.inspect_source(source, "object_detection")
    assert error.value.code == "cv_source_link"


def task_view_states(client, task_id):
    return client.get(f"/api/v1/cv/tasks/{task_id}").json()["task"]["stages"]


def create_task(client, task_type="object_detection", classes=("麦穗",)) -> dict:
    response = client.post("/api/v1/cv/tasks", json={
        "name": "麦穗检测", "task_type": task_type, "classes": list(classes),
        "applicability": {"crop": "小麦", "view": "UAV nadir"}})
    assert response.status_code == 200, response.text
    return response.json()


def imported(client, task, source: Path, **extra) -> dict:
    client.app.state.access.grant(str(source))
    response = client.post("/api/v1/cv/datasets:import", json={
        "task_id": task["id"], "path": str(source), "name": "麦穗样本"} | extra)
    assert response.status_code == 200, response.text
    job = wait_cv_job(client, response.json()["id"])
    assert job["state"] == "succeeded", job
    detail = client.get(f"/api/v1/cv/tasks/{task['id']}").json()
    return detail["datasets"][-1]


def test_workshop_scope_and_shared_slots(workshop):
    state = workshop.app.state
    assert state.modelops_jobs.gpu_slot is state.jobs.gpu_slot
    assert state.modelops_jobs.slots is state.jobs.slots
    assert state.modelops_workspace.path is None
    response = workshop.get("/api/v1/agent/folders", headers={"X-Agent-Scope": "modelops"})
    assert response.status_code == 200, response.text
    assert state.modelops_workspace.path is not None
    assert state.modelops_workspace.list("project")[0]["name"] == "模型工坊"
    # Without the header the home runtime answers; the workshop keeps its own database.
    assert workshop.get("/api/v1/agent/folders").status_code == 200
    assert state.home_runtime.ws.path != state.modelops_workspace.path


def test_workshop_conversation_rebinds_to_one_latest_task(workshop):
    from app.cv.tasks import link_conversation, task_for_conversation

    first = create_task(workshop)
    second = create_task(workshop, "instance_segmentation", ("稻穗",))
    ws = workshop.app.state.modelops_workspace.ensure()
    link_conversation(ws, first["id"], "conversation-1")
    link_conversation(ws, second["id"], "conversation-1")
    assert "conversation-1" not in ws.get("cv_task", first["id"])["data"]["conversation_ids"]
    assert ws.get("cv_task", second["id"])["data"]["conversation_ids"] == ["conversation-1"]
    assert task_for_conversation(ws, "conversation-1") == second["id"]


def test_import_snapshot_split_freeze_and_runtime_guard(workshop, tmp_path):
    task = create_task(workshop)
    source = yolo_dataset(tmp_path / "数据 集")
    dataset = imported(workshop, task, source, group_by="pattern", group_pattern=r"(plot\w)_")
    assert dataset["data"]["image_count"] == 18
    assert dataset["data"]["object_count"] == 36
    assert dataset["data"]["group_count"] == 6
    assert dataset["data"]["classes"] == ["麦穗"]

    snapshot = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": dataset["id"]}).json()
    again = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": dataset["id"]}).json()
    assert again["id"] == snapshot["id"]
    split = workshop.post("/api/v1/cv/splits", json={
        "snapshot_id": snapshot["id"], "ratios": [0.6, 0.2, 0.2], "seed": 3}).json()
    root = workshop.app.state.modelops_workspace.require()
    document = json.loads((root / f"splits/{split['id']}.json").read_text("utf-8"))
    frozen = json.loads((root / f"snapshots/{snapshot['id']}.json").read_text("utf-8"))
    subsets_by_group: dict[str, set] = {}
    for image in frozen["images"]:
        subsets_by_group.setdefault(image["groups"]["group"], set()).add(document["assignment"][image["id"]])
    assert all(len(subsets) == 1 for subsets in subsets_by_group.values())
    assert all(document["counts"][name] > 0 for name in ("train", "val", "test"))

    # Frozen blobs do not follow later edits of the source.
    first = frozen["images"][0]
    blob = root / first["blob"]
    before = cv_dataset.file_digest(blob)
    picture(source / first["file"], value=123)
    assert cv_dataset.file_digest(blob) == before == first["sha256"]

    response = workshop.post("/api/v1/cv/training", json={"split_id": split["id"], "epochs": 1})
    assert response.status_code == 409
    assert response.json()["code"] == "cv_runtime_missing"
    detail = workshop.get(f"/api/v1/cv/tasks/{task['id']}").json()
    stages = {item["stage"]: item["state"] for item in detail["task"]["stages"]}
    assert stages["annotation"] == "done" and stages["training"] == "pending"
    assert detail["readiness"]["next_stage"] == "search"
    assert {item["code"] for item in detail["readiness"]["actions"]} >= {
        "search_models", "install_runtime", "start_training"
    }


def test_import_requires_granted_path(workshop, tmp_path):
    task = create_task(workshop)
    source = yolo_dataset(tmp_path / "ungranted")
    response = workshop.post("/api/v1/cv/datasets:import", json={
        "task_id": task["id"], "path": str(source), "name": "x"})
    assert response.status_code == 403


def test_inspect_and_import_paired_masks_without_conversion_script(workshop, tmp_path):
    task = create_task(workshop, "instance_segmentation", ("rice_panicle",))
    source = mask_dataset(tmp_path / "水稻 分割")
    workshop.app.state.access.grant(str(source))
    inspection = workshop.post("/api/v1/cv/datasets:inspect", json={
        "task_id": task["id"], "path": str(source)}).json()
    assert inspection["detected_format"] == "mask_folder"
    assert inspection["compatible"] is True
    assert inspection["image_count"] == inspection["matched_pair_count"] == 3
    assert inspection["annotation_file_count"] == 3
    assert inspection["suggested_group_by"] == "pattern"
    assert "DJI_" in inspection["suggested_group_pattern"]
    assert inspection["suggested_group_count"] == 3
    assert inspection["source_split_leakage_groups"] == 0

    dataset = imported(
        workshop, task, source, data_format="mask_folder", group_by="pattern",
        group_pattern=inspection["suggested_group_pattern"],
    )
    assert dataset["data"]["format"] == "mask_folder"
    assert dataset["data"]["image_count"] == 3
    assert dataset["data"]["object_count"] == 6
    assert dataset["data"]["group_count"] == 3
    root = workshop.app.state.modelops_workspace.require()
    annotation = json.loads((root / f"annotations/{dataset['data']['annotation_set_id']}/r0001.json")
                            .read_text("utf-8"))
    assert all(len(item["objects"]) == 2 for item in annotation["items"])
    assert all(obj["polygon"] for item in annotation["items"] for obj in item["objects"])
    response = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": dataset["id"]})
    assert response.status_code == 200, response.text


def test_dataset_sample_preview_renders_detection_annotations(workshop, tmp_path):
    task = create_task(workshop)
    dataset = imported(workshop, task, yolo_dataset(tmp_path / "preview", plots=("A",), tiles=2))
    response = workshop.get(f"/api/v1/cv/datasets/{dataset['id']}/samples", params={"limit": 1})
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["task_type"] == "object_detection"
    assert page["total"] == 2
    assert page["samples"][0]["object_count"] == 2
    assert page["samples"][0]["class_counts"] == {"麦穗": 2}

    image = workshop.get(page["samples"][0]["preview_url"])
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(image.content)) as preview:
        assert preview.size == (64, 48)
    raw = workshop.get(page["samples"][0]["preview_url"], params={"overlay": "false", "full": "true"})
    assert raw.status_code == 200
    assert raw.headers["etag"] != image.headers["etag"]
    assert raw.content != image.content


def test_semantic_mask_dataset_import_and_preview(workshop, tmp_path):
    task = create_task(workshop, "semantic_segmentation", ("rice_panicle",))
    source = mask_dataset(tmp_path / "semantic", groups=3)
    workshop.app.state.access.grant(str(source))
    inspection = workshop.post("/api/v1/cv/datasets:inspect", json={
        "task_id": task["id"], "path": str(source),
    })
    assert inspection.status_code == 200, inspection.text
    assert inspection.json()["compatible"] is True
    dataset = imported(workshop, task, source, data_format="mask_folder")
    page = workshop.get(f"/api/v1/cv/datasets/{dataset['id']}/samples", params={"limit": 2}).json()
    assert page["task_type"] == "semantic_segmentation"
    assert page["samples"][0]["object_count"] == 2
    preview = workshop.get(page["samples"][0]["preview_url"])
    assert preview.status_code == 200 and preview.headers["content-type"] == "image/jpeg"

    snapshot = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": dataset["id"]}).json()
    split = workshop.post("/api/v1/cv/splits", json={"snapshot_id": snapshot["id"]}).json()
    # Semantic tasks train SegFormer; YOLO is refused before any runtime work.
    response = workshop.post("/api/v1/cv/training", json={"split_id": split["id"], "family": "yolo"})
    assert response.status_code == 400 and response.json()["code"] == "cv_family_task_mismatch"
    response = workshop.post("/api/v1/cv/training", json={"split_id": split["id"]})
    assert response.status_code == 409
    assert response.json()["code"] == "cv_runtime_missing"


def test_semantic_label_maps_are_exact_and_exported_for_training(workshop, tmp_path):
    task = create_task(workshop, "semantic_segmentation", ("rice_panicle",))
    source = mask_dataset(tmp_path / "semantic", groups=3)
    holed = source / "train" / "masks" / "DJI_20250903104509_0000_000_001.png"
    mask = np.asarray(Image.open(holed)).copy()
    mask[28:32, 40:44] = 0  # A hole the outer polygons cannot represent.
    Image.fromarray(mask).save(holed)
    dataset = imported(workshop, task, source, data_format="mask_folder")
    snapshot = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": dataset["id"]}).json()
    split = workshop.post("/api/v1/cv/splits", json={"snapshot_id": snapshot["id"]}).json()
    root = workshop.app.state.modelops_workspace.require()
    frozen = cv_dataset.read_document(root / snapshot["data"]["path_rel"], snapshot["data"]["sha256"])
    assert all(image["mask"]["encoding"] == "class_index_png" for image in frozen["images"])
    image = next(item for item in frozen["images"] if item["file"].endswith("_0000_000_001.png"))
    labels = cv_dataset.semantic_label_map(root, image)
    assert labels.dtype == np.uint8 and set(np.unique(labels)) == {0, 1}
    assert np.array_equal(labels, (mask > 0).astype(np.uint8))
    document = cv_dataset.read_document(root / split["data"]["path_rel"])
    exported = cv_dataset.export_semantic(root, frozen, document, tmp_path / "导出 数据", ("train", "val", "test"))
    listing = json.loads(exported.read_text("utf-8"))
    assert listing["labels"] == ["background", "rice_panicle"]
    assert sum(len(items) for items in listing["subsets"].values()) == 3
    entry = next(item for items in listing["subsets"].values() for item in items
                 if item["image_id"] == image["id"])
    assert np.array_equal(np.asarray(Image.open(entry["mask"])), labels)
    # Snapshots without label maps (COCO polygons, earlier imports) rasterize their polygons.
    polygon_only = image | {"mask": None}
    assert cv_dataset.semantic_label_map(root, polygon_only)[10, 10] == 1


def test_detection_import_rejects_zero_effective_labels(workshop, tmp_path):
    task = create_task(workshop)
    source = tmp_path / "empty-labels"
    (source / "data.yaml").parent.mkdir(parents=True)
    (source / "data.yaml").write_text("names: [wheat]\n", "utf-8")
    picture(source / "images" / "a.png")
    workshop.app.state.access.grant(str(source))
    response = workshop.post("/api/v1/cv/datasets:import", json={
        "task_id": task["id"], "path": str(source), "name": "空标注", "data_format": "yolo"})
    assert response.status_code == 200, response.text
    job = wait_cv_job(workshop, response.json()["id"])
    assert job["state"] == "failed" and job["error_code"] == "cv_no_annotations"
    assert workshop.get(f"/api/v1/cv/tasks/{task['id']}").json()["datasets"] == []


def test_coco_and_class_folder_import(tmp_path):
    coco = tmp_path / "coco"
    picture(coco / "images" / "a.png", (40, 30))
    picture(coco / "images" / "b.png", (40, 30))
    (coco / "annotations").mkdir()
    (coco / "annotations" / "instances.json").write_text(json.dumps({
        "images": [{"id": 1, "file_name": "a.png", "width": 40, "height": 30},
                   {"id": 2, "file_name": "b.png", "width": 40, "height": 30}],
        "categories": [{"id": 7, "name": "虫"}, {"id": 3, "name": "病斑"}],
        "annotations": [
            {"id": 1, "image_id": 1, "category_id": 7, "bbox": [1, 2, 10, 8],
             "segmentation": [[1, 2, 11, 2, 11, 10, 1, 10]]},
            {"id": 2, "image_id": 2, "category_id": 3, "bbox": [3, 3, 5, 5], "segmentation": []},
        ]}), "utf-8")
    workshop = tmp_path / "ws"
    manifest, revision = cv_dataset.import_dataset(workshop, coco, task_type="object_detection")
    assert manifest["classes"] == ["病斑", "虫"]
    objects = {item["image_id"]: item["objects"] for item in revision["items"]}
    assert objects["i000001"][0]["class_id"] == 1 and objects["i000001"][0]["bbox"] == [1, 2, 10, 8]
    _, segmentation = cv_dataset.import_dataset(workshop, coco, task_type="instance_segmentation")
    assert sum(len(item["objects"]) for item in segmentation["items"]) == 1

    folders = tmp_path / "folders"
    for split in ("train", "val"):
        for label in ("拔节期", "抽穗期"):
            for index in range(2):
                picture(folders / split / label / f"{index}.jpg")
    manifest, revision = cv_dataset.import_dataset(workshop, folders, task_type="image_classification")
    assert manifest["classes"] == ["抽穗期", "拔节期"] or manifest["classes"] == sorted(["拔节期", "抽穗期"])
    assert {image["groups"]["source_split"] for image in manifest["images"]} == {"train", "val"}
    snapshot = cv_dataset.snapshot_document(manifest, revision, {})
    exported = cv_dataset.export_yolo(workshop, snapshot, {"assignment": {
        image["id"]: "train" for image in snapshot["images"]}}, tmp_path / "export", ("train",))
    folders_out = sorted(item.name for item in (exported / "train").iterdir())
    assert folders_out == [f"000_{manifest['classes'][0]}", f"001_{manifest['classes'][1]}"]


def test_split_rejects_source_leakage_and_too_few_groups():
    images = [{"id": f"i{index}", "groups": {"group": "g1" if index < 2 else f"g{index}",
                                             "source_split": "train" if index == 0 else "test"}}
              for index in range(4)]
    with pytest.raises(UserError) as error:
        cv_dataset.split_document({"images": images}, strategy="source")
    assert error.value.code == "cv_split_leakage"
    with pytest.raises(UserError) as error:
        cv_dataset.split_document({"images": images[:2]})
    assert error.value.code == "cv_too_few_groups"


def test_yolo_names_parser():
    assert cv_dataset._parse_yaml_names("names: ['a', \"b\"]\n") == ["a", "b"]
    assert cv_dataset._parse_yaml_names("names:\n  0: 麦穗\n  1: 茎\n") == ["麦穗", "茎"]
    assert cv_dataset._parse_yaml_names("names:\n  - x\n  - y\n") == ["x", "y"]


def test_end_to_end_decoder_and_output_format():
    from app.legacy_models.inference import END_TO_END, decode
    from app.model_library import detection_output_format

    output = np.zeros((1, 300, 6), dtype=np.float32)
    output[0, 0] = [110, 60, 210, 160, 0.9, 1]
    output[0, 1] = [0, 0, 10, 10, 0.1, 0]
    rows = decode(output, ["a", "b"], ratio=0.5, dx=10, dy=20, width=600, height=600,
                  confidence=0.25, layout=END_TO_END)
    assert rows == [{"box": [200.0, 80.0, 200.0, 200.0], "class_id": 1, "class_name": "b",
                     "confidence": pytest.approx(0.9)}]
    assert detection_output_format({"outputs": [{"shape": [1, 300, 6]}]}, 2) == END_TO_END
    assert detection_output_format({"outputs": [{"shape": [1, 6, 8400]}]}, 2) == "xywh_class_scores"
    assert detection_output_format({"outputs": [{"shape": [1, 5, 8400]}]}, 1) == "xywh_class_scores"


def _tiny_end2end_onnx(path: Path) -> None:
    import onnx
    from onnx import TensorProto, helper

    constant = helper.make_tensor("rows", TensorProto.FLOAT, [1, 300, 6], [0.0] * 1800)
    graph = helper.make_graph(
        [helper.make_node("Constant", [], ["output0"], value=constant)], "tiny",
        [helper.make_tensor_value_info("images", TensorProto.FLOAT, [1, 3, 64, 64])],
        [helper.make_tensor_value_info("output0", TensorProto.FLOAT, [1, 300, 6])])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 8
    onnx.save(model, path)


def test_register_requires_evaluation_then_default_switch(workshop, tmp_path):
    from app import model_library
    from app.cv import service
    from app.cv.schemas import DefaultModelRequest, RegisterRequest, SnapshotRequest, SplitRequest

    ws = workshop.app.state.modelops_workspace.ensure()
    task = create_task(workshop)
    dataset = imported(workshop, task, yolo_dataset(tmp_path / "src"), group_by="pattern",
                       group_pattern=r"(plot\w)_")
    snapshot = service.create_snapshot(ws, SnapshotRequest(dataset_id=dataset["id"]))
    split = service.create_split(ws, SplitRequest(snapshot_id=snapshot["id"]))
    candidate_dir = ws.require() / "candidates" / "c1"
    candidate_dir.mkdir(parents=True)
    _tiny_end2end_onnx(candidate_dir / "model.onnx")
    description = model_library.describe_onnx(candidate_dir / "model.onnx")
    digest = cv_dataset.file_digest(candidate_dir / "model.onnx")
    candidate = {
        "id": "c1", "training_run_id": "r1", "job_id": "j1", "split_id": split["id"],
        "snapshot_id": snapshot["id"], "family": "yolo", "task_type": "object_detection",
        "classes": ["麦穗"], "dir_rel": "candidates/c1", "onnx_rel": "candidates/c1/model.onnx",
        "weights_rel": "candidates/c1/weights.pt", "onnx_sha256": digest,
        "size_bytes": (candidate_dir / "model.onnx").stat().st_size, "input_size": [64, 64],
        "output_format": model_library.detection_output_format(description, 1),
        "base": {"repo_id": "Ultralytics/YOLO26", "filename": "yolo26n.pt", "revision": "0" * 40},
        "recipe": {"family": "yolo", "model_size": "n"}}
    params = {"task_id": task["id"], "training_run_id": "r1",
              "recipe": {"family": "yolo", "model_size": "n"}, "split_id": split["id"]}
    with ws.session() as session:
        service.publish_cv(ws, session, "j1", {"params": params}, {"op": "train", "candidate": candidate})
    assert ws.get("cv_candidate", "c1")["name"] == f"{task['name']} · yolo26n"
    with pytest.raises(UserError) as error:
        service.register_candidate(ws, RegisterRequest(candidate_id="c1", name="麦穗 YOLO26n"))
    assert error.value.code == "cv_evaluation_missing"

    evaluation = {"id": "e1", "candidate_id": "c1", "split_id": split["id"], "test_images": 3,
                  "test_groups": 1, "metrics": {"map50": 0.5}, "onnx_metrics": {"map50": 0.5},
                  "counts": {"n": 3, "mae": 1.0}, "parity": {"passed": True}}
    with ws.session() as session:
        service.publish_cv(ws, session, "j2", {"params": {
            "candidate": candidate, "split_id": split["id"], "task_id": task["id"]}},
            {"op": "evaluate", "evaluation": evaluation})
    assert ws.get("cv_split", split["id"])["data"]["evaluation_count"] == 1
    response = workshop.post("/api/v1/cv/candidates/c1:register", json={
        "candidate_id": "c1", "name": "麦穗 YOLO26n", "slug": "wheat-yolo26n-v1", "training_gsd_cm": 1.25})
    assert response.status_code == 200, response.text
    model = model_library.resolve(response.json()["id"])
    assert model.id == "wheat-yolo26n-v1" and model.scope == "user" and model.family == "yolo"
    assert model.training_gsd_cm == 1.25 and model.provenance["training_gsd_source"] == "explicit"
    assert model_library.task_compatible(model.task, "panicle_detection") is True
    assert model_library.task_compatible("instance_segmentation", "plot_segmentation") is True
    assert model.preprocessing["output"] == "end2end_xyxy_score_class"
    assert model.lineage["split_sha256"] == split["data"]["sha256"]
    assert model.evaluation["evaluation_id"] == "e1"
    again = service.register_candidate(ws, RegisterRequest(candidate_id="c1", name="麦穗 YOLO26n"))
    assert again.id == model.id

    entry = service.set_default_model(ws, DefaultModelRequest(
        slot="legacy:tiller_count", model_id=model.id, reason="测试", task_id=task["id"]))
    assert entry["previous"] is None
    assert model_library.default_model("legacy:tiller_count") == model.id
    with pytest.raises(UserError) as error:
        model_library.remove(model.id)
    assert error.value.code == "model_in_use"
    with pytest.raises(UserError):
        service.set_default_model(ws, DefaultModelRequest(slot="legacy:growth_stage", model_id=model.id))
    service.set_default_model(ws, DefaultModelRequest(slot="legacy:tiller_count", model_id=None))
    assert model_library.default_model("legacy:tiller_count") is None
    history = model_library.read_defaults()["history"]
    assert [item["model_id"] for item in history] == [model.id, None]
    stages = {item["stage"]: item["state"] for item in task_view_states(workshop, task["id"])}
    assert stages["training"] == "done" and stages["evaluation"] == "done" and stages["registration"] == "done"
    releases = workshop.get(f"/api/v1/cv/tasks/{task['id']}").json()["releases"]
    assert [item["data"]["action"] for item in releases] == ["register", "set_default"]
    changes = [item["data"]["id"] for item in workshop.app.state.modelops_jobs.events.after(0)
               if item["event"] == "domain.changed" and item["data"].get("kind") == "model_release"]
    assert {item["id"] for item in releases}.issubset(changes)
    assert len(changes) == 3  # register, set and clear


@pytest.mark.parametrize("slug", ["rice-panicle-b0", "rice-panicle-b0-v1", "rice-panicle-b0-v1-v1",
                                 "rice-panicle-b0-version-2", "rice-panicle-b0-v1.2.3"])
def test_version_uses_base_slug_and_reserves_existing_versions(tmp_path, monkeypatch, slug):
    from app import model_library

    monkeypatch.setenv("YZPT_CONFIG", str(tmp_path))
    monkeypatch.setattr(model_library, "scan", lambda *, task: [SimpleNamespace(id="rice-panicle-b0-v1-v1")])
    assert model_library.next_version_id(slug) == "rice-panicle-b0-v2"


@pytest.mark.parametrize("slug", ["rice-yolo-v8", "rice-yolo-v8-v1", "rice-yolo-v8-v1-v1",
                                 "rice-yolo-v8-version-2"])
def test_release_version_keeps_versioned_architecture(tmp_path, monkeypatch, slug):
    from app import model_library

    monkeypatch.setenv("YZPT_CONFIG", str(tmp_path))
    existing = [SimpleNamespace(id="rice-yolo-v8")]
    monkeypatch.setattr(model_library, "scan", lambda *, task: existing)
    assert model_library.next_version_id(slug) == "rice-yolo-v8-v1"
    existing.append(SimpleNamespace(id="rice-yolo-v8-v1"))
    assert model_library.next_version_id(slug) == "rice-yolo-v8-v2"


def test_candidate_training_gsd_uses_frozen_train_subset_and_resize(workshop):
    from app.cv import service

    ws = workshop.app.state.modelops_workspace.ensure()
    root = ws.require()
    snapshot = {"images": [
        {"id": "a", "width": 128, "height": 128, "gsd_xy_m": [.01, .01]},
        {"id": "b", "width": 64, "height": 64, "groups": {"gsd": .02}},
        {"id": "c", "width": 64, "height": 64},
    ]}
    split = {"assignment": {"a": "train", "b": "train", "c": "test"}}
    snapshot_path, split_path = "snapshots/test.json", "splits/test.json"
    ws.add("cv_snapshot", {"path_rel": snapshot_path,
                           "sha256": cv_dataset.write_document(root / snapshot_path, snapshot)},
           identifier="gsd-snapshot")
    ws.add("cv_split", {"path_rel": split_path, "sha256": cv_dataset.write_document(root / split_path, split)},
           identifier="gsd-split")
    ws.add("cv_candidate", {"task_type": "semantic_segmentation", "input_size": [64, 64],
                            "snapshot_id": "gsd-snapshot", "split_id": "gsd-split"}, identifier="gsd-model")
    assert service.candidate_training_gsd(ws, "gsd-model") == pytest.approx(2)
    split["assignment"]["c"] = "train"
    assert service._fixed_training_gsd_cm(snapshot, split, [64, 64]) is None
    snapshot["images"][2]["gsd_xy_m"] = [.02, .04]
    assert service._fixed_training_gsd_cm(snapshot, split, [64, 64]) is None


def test_runner_protocol_keeps_non_ascii_paths_under_isolated_mode(tmp_path, capsys):
    from app.cv import runner, runtime

    path = str(tmp_path / "语义 冒烟" / "best.onnx")
    runner.emit("result", onnx=path, message="训练 1/2")
    line = capsys.readouterr().out
    # The console code page of `python -I` must not matter: protocol lines are pure ASCII.
    assert line.isascii()
    assert json.loads(line[len(runner.PREFIX):]) == {"type": "result", "onnx": path, "message": "训练 1/2"}
    script = tmp_path / "说明.py"
    script.write_text(
        "import json, sys\n"
        "print('@@YZPT ' + json.dumps({'type': 'result', 'encoding': sys.stdout.encoding}), flush=True)\n",
        "utf-8")
    cancel_file = tmp_path / "cancel"
    result = runtime.supervise([sys.executable, "-I", "-X", "utf8", str(script)], tmp_path / "日志",
                               cancel=None, on_message=lambda _message: None,
                               environment=runtime.runner_environment(cancel_file))
    assert result["encoding"].lower().replace("-", "") == "utf8"


def test_runner_supervision_relays_and_cancels(tmp_path):
    from app.cv import runtime

    script = tmp_path / "runner.py"
    script.write_text(
        "import json, os, sys, time\n"
        "print('@@YZPT ' + json.dumps({'type': 'progress', 'value': 0.5, 'message': 'half'}), flush=True)\n"
        "print('noise from library', flush=True)\n"
        "if sys.argv[1] == 'wait':\n"
        "    while not os.path.exists(os.environ['YZPT_CANCEL_FILE']):\n"
        "        time.sleep(0.05)\n"
        "    sys.exit(130)\n"
        "print('@@YZPT ' + json.dumps({'type': 'result', 'ok': True}), flush=True)\n", "utf-8")
    seen = []
    environment = runtime.runner_environment(tmp_path / "cancel.requested")
    result = runtime.supervise([sys.executable, "-I", str(script), "done"], tmp_path / "a",
                               cancel=threading.Event(), on_message=seen.append, environment=environment)
    assert result["ok"] is True and seen[0]["value"] == 0.5
    assert "noise from library" in (tmp_path / "a" / "stdout.log").read_text("utf-8")

    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    environment = runtime.runner_environment(tmp_path / "b" / "cancel.requested")
    with pytest.raises(UserError) as error:
        runtime.supervise([sys.executable, "-I", str(script), "wait"], tmp_path / "b", cancel=cancel,
                          on_message=lambda _message: None, environment=environment)
    assert error.value.code == "cancelled"
    record = json.loads((tmp_path / "b" / "process.json").read_text("utf-8"))
    assert record["state"] == "cancelled" and record["exit_code"] == 130
    import psutil

    assert not psutil.pid_exists(record["pid"]) or psutil.Process(record["pid"]).status() == "zombie"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object process tree")
def test_cv_runner_reaps_descendant_holding_the_log_pipe(tmp_path):
    import psutil

    from app.cv import runtime

    child = tmp_path / "子进程.py"
    child.write_text("import time\ntime.sleep(30)\n", "utf-8")
    script = tmp_path / "启动器.py"
    script.write_text(
        "import json, os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-I', sys.argv[1]])\n"
        "print('@@YZPT ' + json.dumps({'type': 'progress', 'child_pid': child.pid}), flush=True)\n"
        "while not os.path.exists(os.environ['YZPT_CANCEL_FILE']):\n"
        "    time.sleep(0.05)\n"
        "sys.exit(130)\n", "utf-8",
    )
    cancel = threading.Event()
    children = []

    def started(message):
        children.append(psutil.Process(message["child_pid"]))
        cancel.set()

    started_at = time.monotonic()
    with pytest.raises(UserError) as error:
        runtime.supervise(
            [sys.executable, "-I", "-X", "utf8", str(script), str(child)], tmp_path / "日志",
            cancel=cancel, on_message=started,
            environment=runtime.runner_environment(tmp_path / "cancel.requested"),
            timeout_seconds=10,
        )
    assert error.value.code == "cancelled"
    assert time.monotonic() - started_at < 5
    assert children and all(not process.is_running() for process in children)


def test_runtime_status_reports_missing(tmp_path, monkeypatch):
    from app.cv import runtime

    monkeypatch.setenv("YZPT_CV_RUNTIME", str(tmp_path / "absent"))
    status = runtime.status()
    assert status.state == "missing" and status.spec_available and status.lock_sha256


def _scripted(client, runtime, script, seen):
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    async def stream(messages, info):
        if info.instructions and "Name this conversation" in info.instructions:
            yield "建模任务"
            return
        seen.setdefault("instructions", []).append(info.instructions or "")
        # Changed instruction blocks are appended to the request rather than rewriting the prefix.
        seen.setdefault("requests", []).append("\n".join([info.instructions or "", *(
            str(part.content) for message in messages for part in message.parts
            if getattr(part, "part_kind", None) == "user-prompt")]))
        seen.setdefault("tools", []).append({tool.name for tool in info.function_tools})
        async for item in script(messages, info):
            yield item

    runtime.model_factory = lambda _config: FunctionModel(
        function=lambda *_: ModelResponse(parts=[TextPart("建模任务")]), stream_function=stream)


def _results(messages):
    from pydantic_ai.messages import ToolReturnPart

    return [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]


def test_cv_agent_runs_in_workshop_with_bound_task(workshop):
    from pydantic_ai.models.function import DeltaToolCall
    from test_agent_runtime import configure

    configure(workshop)
    task = create_task(workshop)
    seen: dict = {}

    async def script(messages, _info):
        if not _results(messages):
            yield {0: DeltaToolCall(name="read_modelling_task", json_args="{}", tool_call_id="read")}
        else:
            seen["result"] = _results(messages)[-1].content
            yield "任务已读取"

    scoped = {"X-Agent-Scope": "modelops"}
    _scripted(workshop, workshop.app.state.modelops_runtime, script, seen)
    response = workshop.post("/api/v1/agent/runs", headers=scoped, json={
        "request_id": "cv-1", "prompt": "看看这个建模任务", "task_id": task["id"]})
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        run = workshop.get(f"/api/v1/agent/runs/{run_id}", headers=scoped).json()
        if run["status"] not in {"queued", "running"}:
            break
        time.sleep(0.1)
    assert run["status"] == "completed", run
    assert "CV Model Ops Agent" in seen["instructions"][0]
    assert f"task_id={task['id']}" in seen["instructions"][0]
    tools = seen["tools"][0]
    assert {"read_modelling_task", "inspect_modelling_readiness", "inspect_cv_dataset_source",
            "import_cv_dataset",
            "submit_cv_training", "install_cv_runtime"} <= tools
    assert "read_workspace_context" not in tools and "create_project" not in tools
    assert seen["result"].task.id == task["id"]
    # The conversation is linked to the task and only visible in the workshop scope.
    detail = workshop.get(f"/api/v1/cv/tasks/{task['id']}").json()
    assert detail["task"]["conversation_ids"] == [run["conversation_id"]]
    # Without the scope header the run id still resolves to the workshop runtime that holds it.
    assert workshop.get(f"/api/v1/agent/runs/{run_id}").json()["conversation_id"] == run["conversation_id"]
    # A task id outside the workshop is rejected.
    response = workshop.post("/api/v1/agent/runs", json={
        "request_id": "cv-2", "prompt": "x", "task_id": task["id"]})
    assert response.status_code in {404, 409}


def test_cv_agent_accepts_explicit_prompt_directory_as_read_only_source(workshop, tmp_path):
    from pydantic_ai.models.function import DeltaToolCall
    from test_agent_runtime import configure

    configure(workshop)
    task = create_task(workshop)
    source = yolo_dataset(tmp_path / "用户 数据集")
    seen: dict = {}

    async def script(messages, _info):
        results = _results(messages)
        if not results:
            yield {0: DeltaToolCall(
                name="inspect_cv_dataset_source",
                json_args=json.dumps({"request": {"task_id": task["id"], "path": str(source)}}),
                tool_call_id="inspect",
            )}
        else:
            seen["inspection"] = results[-1].content
            yield "数据目录已检查"

    scoped = {"X-Agent-Scope": "modelops"}
    _scripted(workshop, workshop.app.state.modelops_runtime, script, seen)
    response = workshop.post("/api/v1/agent/runs", headers=scoped, json={
        "request_id": "cv-prompt-source", "prompt": f"导入 {source}", "task_id": task["id"],
    })
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        run = workshop.get(f"/api/v1/agent/runs/{run_id}", headers=scoped).json()
        if run["status"] not in {"queued", "running"}:
            break
        time.sleep(0.1)
    assert run["status"] == "completed", (run, seen)
    assert seen["inspection"]["compatible"] is True
    assert workshop.app.state.access.selected_source(str(source)) == source.resolve()
    with pytest.raises(UserError, match="文件对话框"):
        workshop.app.state.access.selected(str(source))


def test_cv_agent_can_load_managed_application_repair(workshop, monkeypatch):
    from pydantic_ai.models.function import DeltaToolCall
    from test_agent_runtime import configure

    monkeypatch.setenv("YZPT_MANAGED_BACKEND", "1")
    configure(workshop)
    task = create_task(workshop)
    seen: dict = {}

    async def script(messages, _info):
        results = _results(messages)
        if not results:
            yield {0: DeltaToolCall(
                name="discover_capabilities",
                json_args=json.dumps({"capability_id": "backend_maintenance"}),
                tool_call_id="discover",
            )}
        elif len(results) == 1:
            assert results[-1].content[0]["availability"] == "available"
            yield {0: DeltaToolCall(
                name="load_capability", json_args=json.dumps({"id": "backend_maintenance"}),
                tool_call_id="load",
            )}
        else:
            yield "修复能力已就绪"

    _scripted(workshop, workshop.app.state.modelops_runtime, script, seen)
    response = workshop.post("/api/v1/agent/runs", headers={"X-Agent-Scope": "modelops"}, json={
        "request_id": "cv-repair", "prompt": "检查并补足导入能力", "task_id": task["id"],
    })
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        run = workshop.get(
            f"/api/v1/agent/runs/{run_id}", headers={"X-Agent-Scope": "modelops"},
        ).json()
        if run["status"] not in {"queued", "running"}:
            break
        time.sleep(0.1)
    assert run["status"] == "completed", (run, seen)
    assert {"list_application_sources", "find_application_sources", "search_application_source",
            "open_backend_source", "stage_backend_repair", "read_backend_repair"} <= seen["tools"][-1]
    assert "list_files" not in seen["tools"][-1]
    # Runs the renderer has not tagged yet (repair resumes, approval successors) still resolve to
    # the workshop runtime that holds them; listings stay separate.
    untagged = workshop.get(f"/api/v1/agent/runs/{run_id}")
    assert untagged.status_code == 200, untagged.text
    assert untagged.json()["conversation_id"] == run["conversation_id"]
    assert workshop.get(f"/api/v1/agent/runs/{run_id}/tasks").status_code == 200
    session = f"/api/v1/agent/sessions/{run['conversation_id']}/history"
    assert workshop.get(session).status_code == 200
    assert all(item["id"] != run["conversation_id"]
               for item in workshop.get("/api/v1/agent/sessions").json())
    assert workshop.get("/api/v1/agent/runs/01M8KZZZZZZZZZZZZZZZZZZZZZ").status_code == 404


def test_project_agent_hands_over_a_modelling_task(client, tmp_path, monkeypatch):
    from pydantic_ai.models.function import DeltaToolCall
    from test_agent_runtime import configure, wait_run

    monkeypatch.setenv("YZPT_CONFIG", str(tmp_path / "config"))
    configure(client)
    seen: dict = {}
    request = {"name": "病斑分割", "task_type": "instance_segmentation", "classes": ["病斑"]}

    async def script(messages, _info):
        results = _results(messages)
        if not results:
            yield {0: DeltaToolCall(name="load_capability", json_args=json.dumps({"id": "cv_model_ops_bridge"}),
                                    tool_call_id="load")}
        elif len(results) == 1:
            yield {0: DeltaToolCall(name="hand_over_modelling_task", json_args=json.dumps(
                {"request": request, "handover_note": "库中没有病斑分割模型"}), tool_call_id="hand")}
        else:
            seen["handover"] = results[-1].content
            yield "已创建建模任务"

    _scripted(client, client.app.state.agent_runtime, script, seen)
    response = client.post("/api/v1/agent/runs", json={"request_id": "bridge-1", "prompt": "需要病斑分割模型"})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"], timeout=20)
    assert run["status"] == "completed", run
    task_id = seen["handover"]["task_id"]
    view = client.get(f"/api/v1/cv/tasks/{task_id}").json()["task"]
    assert view["name"] == "病斑分割" and view["origin"]["project_name"] == "测试项目"
    assert view["origin"]["note"] == "库中没有病斑分割模型"


def _example_bundle(root: Path) -> Path:
    from app import model_library

    folder = root / "tiny-heads"
    yolo_dataset(folder / "dataset")
    files = sorted(f"images/{path.name}" for path in (folder / "dataset" / "images").iterdir())
    assignment = {}
    for name in files:
        plot = name.split("plot")[1][0]
        assignment[name] = "test" if plot in "AB" else "val" if plot == "C" else "train"
    (folder / "split.json").write_text(json.dumps({
        "strategy": "grouped", "ratios": [0.6, 0.1, 0.3], "seed": 0, "group_key": "group",
        "assignment": assignment}), "utf-8")
    candidate = folder / "results" / "candidate"
    candidate.mkdir(parents=True)
    _tiny_end2end_onnx(candidate / "model.onnx")
    description = model_library.describe_onnx(candidate / "model.onnx")
    (candidate / "candidate.json").write_text(json.dumps({
        "family": "yolo", "task_type": "object_detection", "classes": ["麦穗"],
        "onnx_sha256": cv_dataset.file_digest(candidate / "model.onnx"),
        "size_bytes": (candidate / "model.onnx").stat().st_size, "input_size": [64, 64],
        "output_format": model_library.detection_output_format(description, 1),
        "val_metrics": {"metrics/mAP50(B)": 0.5}, "epochs": 2, "completed_epoch": 2,
        "base": {"repo_id": "Ultralytics/YOLO26", "filename": "yolo26n.pt", "revision": "0" * 40},
        "recipe": {"family": "yolo", "model_size": "n", "epochs": 2, "imgsz": 64}}), "utf-8")
    training = folder / "results" / "training"
    training.mkdir(parents=True)
    (training / "metrics.jsonl").write_text(
        '{"epoch": 1, "epochs": 2, "metrics": {"metrics/mAP50(B)": 0.4}}\n'
        '{"epoch": 2, "epochs": 2, "metrics": {"metrics/mAP50(B)": 0.5}}\n', "utf-8")
    evaluation = folder / "results" / "evaluation"
    evaluation.mkdir(parents=True)
    (evaluation / "report.json").write_text(json.dumps({
        "test_images": 6, "test_groups": 2, "metrics": {"map50": 0.5}, "onnx_metrics": {"map50": 0.49},
        "counts": {"n": 6, "mae": 1.0}, "parity": {"passed": True},
        "failures": [{"image_id": files[0], "truth": 2, "predicted": 1}]}), "utf-8")
    (folder / "example.json").write_text(json.dumps({
        "schema": "yzpt.cv.example/1", "id": "tiny-heads", "version": "1",
        "task": {"name": "示例任务", "task_type": "object_detection", "classes": ["麦穗"]},
        "dataset": {"name": "示例数据", "path": "dataset", "format": "yolo", "group_by": "pattern",
                    "group_pattern": r"(plot\w)_"},
        "split": "split.json",
        "results": {"candidate": "results/candidate", "training": "results/training",
                    "evaluation": "results/evaluation/report.json"},
        "source": {"dataset": "测试"}}, ensure_ascii=False), "utf-8")
    return folder


def test_bundled_example_installs_once_and_stays_deleted(workshop, tmp_path, monkeypatch):
    examples = tmp_path / "examples"
    _example_bundle(examples)
    monkeypatch.setenv("YZPT_CV_EXAMPLES", str(examples))
    assert workshop.get("/api/v1/cv/examples").json()[0]["state"] == "available"
    workshop.get("/api/v1/cv/tasks")
    job = next(item for item in workshop.get("/api/v1/cv/jobs").json()
               if item["params"]["op"] == "install_example")
    assert wait_cv_job(workshop, job["id"])["state"] == "succeeded"
    # A second listing does not install it again.
    tasks = workshop.get("/api/v1/cv/tasks").json()
    assert [task["name"] for task in tasks] == ["示例任务"]
    assert len([item for item in workshop.get("/api/v1/cv/jobs").json()
                if item["params"]["op"] == "install_example"]) == 1
    detail = workshop.get(f"/api/v1/cv/tasks/{tasks[0]['id']}").json()
    assert detail["datasets"][0]["data"]["image_count"] == 18
    assert detail["splits"][0]["data"]["counts"] == {"train": 9, "val": 3, "test": 6}
    assert detail["training_runs"][0]["job_state"] == "succeeded"
    assert not detail["training_runs"][0]["resumable"]
    candidate = detail["candidates"][0]
    assert candidate["data"]["latest_evaluation_id"] == detail["evaluations"][0]["id"]
    failure = detail["evaluations"][0]["data"]["failures"][0]["image_id"]
    assert failure.startswith("i")  # File names are mapped back to snapshot image ids.
    metrics = workshop.get(f"/api/v1/cv/training/{detail['training_runs'][0]['id']}/metrics").json()
    assert [row["epoch"] for row in metrics] == [1, 2]
    stages = {item["stage"]: item["state"] for item in detail["task"]["stages"]}
    assert stages["training"] == stages["evaluation"] == "done" and stages["registration"] == "pending"
    assert detail["readiness"]["progress"] >= 37
    assert any(item["code"] == "register_candidate" for item in detail["readiness"]["actions"])
    root = workshop.app.state.modelops_workspace.require()
    assert (root / "candidates" / candidate["id"] / "model.onnx").is_file()
    # The recorded evaluation is genuine input for registration in the user's library.
    registered = workshop.post(f"/api/v1/cv/candidates/{candidate['id']}:register", json={
        "candidate_id": candidate["id"], "name": "示例模型"})
    assert registered.status_code == 200, registered.text

    assert workshop.delete(f"/api/v1/cv/tasks/{tasks[0]['id']}").status_code == 200
    assert workshop.get("/api/v1/cv/tasks").json() == []
    assert workshop.get("/api/v1/cv/examples").json()[0]["state"] == "dismissed"
    # Explicitly adding it back works and creates a fresh task.
    response = workshop.post("/api/v1/cv/examples/tiny-heads:install")
    assert response.status_code == 200, response.text
    assert wait_cv_job(workshop, response.json()["id"])["state"] == "succeeded"
    again = workshop.get("/api/v1/cv/tasks").json()
    assert len(again) == 1 and again[0]["id"] != tasks[0]["id"]
    assert workshop.post("/api/v1/cv/examples/tiny-heads:install").status_code == 409


def test_delete_dataset_keeps_frozen_snapshot(workshop, tmp_path):
    task = create_task(workshop)
    dataset = imported(workshop, task, yolo_dataset(tmp_path / "src"), group_by="pattern",
                       group_pattern=r"(plot\w)_")
    snapshot = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": dataset["id"]}).json()
    assert workshop.delete(f"/api/v1/cv/datasets/{dataset['id']}").status_code == 200
    detail = workshop.get(f"/api/v1/cv/tasks/{task['id']}").json()
    assert detail["datasets"] == [] and detail["snapshots"][0]["id"] == snapshot["id"]


def test_bundled_example_manifests_are_valid():
    from app.cv.examples import directory, discover

    folders = [path for path in directory().glob("*") if (path / "example.json").is_file()]
    found = {manifest.id for manifest, _folder in discover()}
    assert {path.name for path in folders} == found
    for manifest, folder in discover():
        assert (folder / manifest.dataset.path).is_dir() and (folder / manifest.split).is_file()


def test_cv_openui_action_survives_workspace_reconnect_and_preserves_task(workshop):
    from pydantic_ai.models.function import DeltaToolCall
    from sqlalchemy import select
    from test_agent_runtime import configure

    from app.db import AgentRun

    configure(workshop)
    task = create_task(workshop)
    scoped = {"X-Agent-Scope": "modelops"}
    runtime = workshop.app.state.modelops_runtime
    seen: dict = {}
    program = "\n".join([
        "root = Stack([form])",
        'form = Form("register", [choice], submit)',
        'choice = Choice("candidate", "候选模型", [Option("c1", "水稻穗分割")])',
        'submit = Button("按此设置注册模型", null, "primary")',
    ])

    async def publish_form(messages, _info):
        results = _results(messages)
        if not results:
            yield {0: DeltaToolCall(
                name="render_ui",
                tool_call_id="ui-reg",
                json_args=json.dumps({"program": program, "surface_id": "ui-reg", "title": "模型注册"}),
            )}
        else:
            assert results[-1].content["status"] == "rendered", results[-1].content
            yield "请确认注册设置"

    _scripted(workshop, runtime, publish_form, seen)
    initial = workshop.post("/api/v1/agent/runs", headers=scoped, json={
        "request_id": "cv-openui-init", "prompt": "准备注册模型", "task_id": task["id"],
    })
    assert initial.status_code == 202, initial.text
    run_id = initial.json()["id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        run = workshop.get(f"/api/v1/agent/runs/{run_id}", headers=scoped).json()
        if run["status"] not in {"queued", "running"}:
            break
        time.sleep(0.05)
    assert run["status"] == "completed", run

    # Simulate an app/backend restart: workspace_id stays identical while workspace_epoch rotates,
    # and earlier continuation turns may only be linked to task_id through conversation_ids.
    ws = workshop.app.state.modelops_workspace
    with ws.session() as session:
        stored = session.scalar(select(AgentRun).where(AgentRun.id == run_id))
        stored.data = stored.data | {"task_id": None}
    ws.connect(ws.require())
    assert ws.epoch != run["workspace_epoch"]
    with pytest.raises(UserError, match="运行所属项目上下文已失效"):
        runtime.repository.update_run(run_id, message="stale")

    seen_follow: dict = {}

    async def handle_submit(_messages, _info):
        yield "模型注册已受理"

    _scripted(workshop, runtime, handle_submit, seen_follow)
    accepted = workshop.post(
        f"/api/v1/agent/runs/{run_id}/openui/ui-reg/actions",
        headers=scoped,
        json={
            "request_id": "reg-click-1",
            "message": "按此设置注册模型",
            "form_name": "register",
            "form_state": {"name": "水稻穗分割"},
        },
    )
    assert accepted.status_code == 202, accepted.text
    next_id = accepted.json()["id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        follow_run = workshop.get(f"/api/v1/agent/runs/{next_id}", headers=scoped).json()
        if follow_run["status"] not in {"queued", "running"}:
            break
        time.sleep(0.05)
    assert follow_run["status"] == "completed", follow_run
    assert follow_run["conversation_id"] == run["conversation_id"]
    assert runtime.repository.get_run(next_id)["task_id"] == task["id"]
    assert "按此设置注册模型" in follow_run["prompt"]
    assert any(f"task_id={task['id']}" in text for text in seen_follow["instructions"])
    surfaces = workshop.get(f"/api/v1/agent/runs/{run_id}/surfaces", headers=scoped).json()
    assert surfaces[0]["submitted"][0]["request_id"] == "reg-click-1"

    # A genuinely foreign workspace_id must still be rejected with 409 workspace_changed.
    with ws.session() as session:
        stored = session.scalar(select(AgentRun).where(AgentRun.id == run_id))
        stored.data = stored.data | {"workspace_id": "foreign-workspace"}
    rejected = workshop.post(
        f"/api/v1/agent/runs/{run_id}/openui/ui-reg/actions",
        headers=scoped,
        json={"request_id": "reg-click-2", "message": "按此设置注册模型"},
    )
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "workspace_changed"


def test_delete_user_model_version_detaches_candidate_and_refuses_defaults(workshop, tmp_path):
    from app import model_library
    from app.cv import service
    from app.cv.schemas import DefaultModelRequest, RegisterRequest, SnapshotRequest, SplitRequest

    ws = workshop.app.state.modelops_workspace.ensure()
    task = create_task(workshop)
    dataset = imported(workshop, task, yolo_dataset(tmp_path / "src"), group_by="pattern",
                       group_pattern=r"(plot\w)_")
    snapshot = service.create_snapshot(ws, SnapshotRequest(dataset_id=dataset["id"]))
    split = service.create_split(ws, SplitRequest(snapshot_id=snapshot["id"]))
    candidate_dir = ws.require() / "candidates" / "c1"
    candidate_dir.mkdir(parents=True)
    _tiny_end2end_onnx(candidate_dir / "model.onnx")
    description = model_library.describe_onnx(candidate_dir / "model.onnx")
    digest = cv_dataset.file_digest(candidate_dir / "model.onnx")
    candidate = {
        "id": "c1", "training_run_id": "r1", "job_id": "j1", "split_id": split["id"],
        "snapshot_id": snapshot["id"], "family": "yolo", "task_type": "object_detection",
        "classes": ["麦穗"], "dir_rel": "candidates/c1", "onnx_rel": "candidates/c1/model.onnx",
        "weights_rel": "candidates/c1/weights.pt", "onnx_sha256": digest,
        "size_bytes": (candidate_dir / "model.onnx").stat().st_size, "input_size": [64, 64],
        "output_format": model_library.detection_output_format(description, 1),
        "base": {"repo_id": "Ultralytics/YOLO26", "filename": "yolo26n.pt", "revision": "0" * 40},
        "recipe": {"family": "yolo", "model_size": "n"}}
    params = {"task_id": task["id"], "training_run_id": "r1",
              "recipe": {"family": "yolo", "model_size": "n"}, "split_id": split["id"]}
    with ws.session() as session:
        service.publish_cv(ws, session, "j1", {"params": params}, {"op": "train", "candidate": candidate})
    evaluation = {"id": "e1", "candidate_id": "c1", "split_id": split["id"], "test_images": 3,
                  "test_groups": 1, "metrics": {"map50": 0.5}, "onnx_metrics": {"map50": 0.5},
                  "counts": {"n": 3, "mae": 1.0}, "parity": {"passed": True}}
    with ws.session() as session:
        service.publish_cv(ws, session, "j2", {"params": {
            "candidate": candidate, "split_id": split["id"], "task_id": task["id"]}},
            {"op": "evaluate", "evaluation": evaluation})
    model = service.register_candidate(ws, RegisterRequest(candidate_id="c1", name="麦穗 YOLO26n"))
    assert model.id in {item.id for item in model_library.scan(task=None)}

    service.set_default_model(ws, DefaultModelRequest(
        slot="legacy:tiller_count", model_id=model.id, reason="测试", task_id=task["id"]))
    with pytest.raises(UserError) as error:
        service.delete_model(ws, model.id, "清理")
    assert error.value.code == "model_in_use"
    service.set_default_model(ws, DefaultModelRequest(slot="legacy:tiller_count", model_id=None))

    removed = service.delete_model(ws, model.id, "用户确认删除")
    assert removed["deleted"] is True and removed["model_id"] == model.id
    assert model.id not in {item.id for item in model_library.scan(task=None)}
    stored = ws.get("cv_candidate", "c1")["data"]
    assert stored["registered_model_id"] is None and stored["removed_model_id"] == model.id
    releases = workshop.get(f"/api/v1/cv/tasks/{task['id']}").json()["releases"]
    assert [item["data"]["action"] for item in releases][-1] == "remove"
    library_changes = [item["data"]["action"] for item in workshop.app.state.modelops_jobs.events.after(0)
                       if item["data"].get("kind") == "model_library"]
    assert library_changes == ["register", "set_default", "set_default", "remove"]


def test_workshop_model_delete_route_publishes_library_changes(workshop):
    from app import model_library

    ws = workshop.app.state.modelops_workspace.ensure()
    cursor = workshop.get("/api/v1/cv/events/cursor").json()["cursor"]
    assert cursor == ws.event_cursor()

    def user_model(identifier: str, *, weights: bool) -> None:
        target = model_library.user_directory() / identifier
        target.mkdir(parents=True)
        if weights:
            (target / "model.onnx").write_bytes(b"onnx")
        manifest = model_library.ModelManifest(
            id=identifier, name=f"{identifier} 模型", task="tiller_detection", file="model.onnx",
            sha256="0" * 64, source="test")
        (target / "model.json").write_text(manifest.model_dump_json(), "utf-8")

    user_model("kept-model-v1", weights=True)
    user_model("broken-model-v1", weights=False)
    listed = {item["id"]: item for item in workshop.get("/api/v1/cv/models").json()}
    assert listed["broken-model-v1"]["available"] is False
    model_library.set_default("legacy:tiller_count", "kept-model-v1")

    in_use = workshop.delete("/api/v1/cv/models/kept-model-v1")
    assert in_use.status_code == 409 and in_use.json()["code"] == "model_in_use"
    bundled = workshop.delete("/api/v1/cv/models/plot-yolo11x-seg-v1")
    assert bundled.status_code == 403 and bundled.json()["code"] == "model_readonly"
    # A version whose weights are missing can still be removed.
    removed = workshop.delete("/api/v1/cv/models/broken-model-v1")
    assert removed.status_code == 200, removed.text
    assert removed.json() == {"deleted": True, "model_id": "broken-model-v1",
                              "name": "broken-model-v1 模型", "task_id": None}
    assert "broken-model-v1" not in {item["id"] for item in workshop.get("/api/v1/cv/models").json()}
    assert workshop.delete("/api/v1/cv/models/broken-model-v1").status_code == 404

    changes = [item["data"] for item in workshop.app.state.modelops_jobs.events.after(cursor)
               if item["event"] == "domain.changed" and item["data"].get("kind") == "model_library"]
    assert [(item["action"], item["id"]) for item in changes] == [("remove", "broken-model-v1")]
    assert workshop.get("/api/v1/cv/events/cursor").json()["cursor"] > cursor


def test_cv_agent_delete_tools_are_write_only(tmp_path):
    from app.capabilities.cv_model_ops import cv_model_ops_tools

    deletes = {"delete_cv_model", "delete_cv_dataset", "delete_modelling_task", "set_default_cv_model"}
    assert deletes <= set(cv_model_ops_tools(Settings(tmp_path)).tools)
    assert not deletes & set(cv_model_ops_tools(Settings(tmp_path), read_only=True).tools)
