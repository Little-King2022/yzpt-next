"""P1 source adapters, provenance and durable import publication."""

import base64
import json
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from PIL import Image
from rasterio.transform import from_origin
from shapely.geometry import box, mapping
from test_modelops import create_task, picture, wait_cv_job
from test_modelops import workshop as modelops_client

from app.core import Settings, UserError
from app.cv import dataset, hub, hub_dataset
from app.cv.local_annotations import _decode_rle
from app.cv.runner import _classification_metrics
from app.cv.schemas import HubDatasetSource
from app.db import Plot, Workspace

workshop = modelops_client


@pytest.fixture
def project(tmp_path):
    path = tmp_path / "田间 项目"
    workspace = Workspace(Settings(tmp_path / "source settings"))
    project_id = workspace.create(path, {"name": "田间试验", "region_code": "320682"})["project"]["id"]
    experiment_id = workspace.add("experiment", {"name": "实验", "code": "EXP"}, project_id)["id"]
    observation_id = workspace.add("observation", {
        "name": "观测", "observed_at": "2026-08-18", "plot_revision": 5,
    }, experiment_id)["id"]
    field_id = workspace.add("field", {"name": "田块", "code": "F01"}, experiment_id)["id"]
    file = path / "rasters" / "正射 影像.tif"
    with rasterio.open(file, "w", driver="GTiff", width=160, height=64, count=3,
                       dtype="uint8", crs="EPSG:32651", transform=from_origin(500000, 3500000, 0.2, 0.2),
                       photometric="RGB") as raster:
        rgb = np.indices((3, 64, 160)).sum(axis=0).astype("uint8")
        raster.write(rgb)
    raster_id = workspace.add("dataset", {
        "name": "RGB", "kind": "raster", "path_rel": file.relative_to(path).as_posix(),
        "meta": {"data_role": "rgb", "count": 3},
    }, observation_id)["id"]
    features = []
    with workspace.session() as session:
        for i in range(6):
            x = 500000 + i * 4
            geom = mapping(box(x + 0.6, 3499992, x + 3, 3499995))
            session.add(Plot(id=f"p{i}", observation_id=observation_id, field_id=field_id,
                             plot_code=f"320682EXPF01P{i + 1:03d}", plot_seq=i + 1, geom=geom,
                             crs="EPSG:32651", data={"material": ("品种甲", "品种乙")[i % 2]},
                             created_at="", updated_at=""))
            features.append({"type": "Feature", "geometry": mapping(box(x + 1, 3499993, x + 2, 3499994)),
                             "properties": {"class": "spike", "plot_id": f"p{i}",
                                            "confidence": 0.9, "model_id": "fixtures"}})
    raster_sha = dataset.file_digest(file)
    run_id = workspace.add("algorithm_run", {
        "name": "检测", "algorithms": ["panicle_count"], "job_id": "detect",
        "input_snapshot": {"sha256": raster_sha, "dataset_id": raster_id},
    }, observation_id)["id"]
    evidence = path / "results" / "phenotyping" / "detect" / "panicle-detections.geojson"
    evidence.parent.mkdir(parents=True)
    evidence.write_text(json.dumps({"type": "FeatureCollection", "crs": "EPSG:32651", "features": features}), "utf-8")
    legacy_id = "legacy:legacy-detect"
    workspace.add("algorithm_run", {
        "name": "旧模型检测", "algorithms": ["tiller_count"], "job_id": "legacy-detect",
        "input_snapshot": {"sha256": raster_sha, "dataset_id": raster_id},
    }, observation_id, legacy_id)
    legacy = path / "results" / "legacy-models" / "legacy-detect" / "detections.geojson"
    legacy.parent.mkdir(parents=True)
    for feature in features:
        feature["properties"]["class_name"] = feature["properties"].pop("class")
    legacy.write_text(json.dumps({"type": "FeatureCollection", "crs": "EPSG:32651", "features": features}), "utf-8")
    workspace.close()
    return path, {"observation_id": observation_id, "raster_id": raster_id}, (run_id, legacy_id), raster_sha


def _submit(client, body):
    result = client.post("/api/v1/cv/datasets:import", json=body)
    assert result.is_success, result.text
    return result.json()["id"]


def _record(client, task, job):
    result = wait_cv_job(client, job)
    assert result["state"] == "succeeded", result
    workspace = client.app.state.modelops_workspace
    record = workspace.get("cv_dataset", result["params"]["dataset_id"])["data"]
    assert any(item["id"] == record["id"] for item in client.get(f"/api/v1/cv/tasks/{task['id']}").json()["datasets"])
    root = workspace.require()
    return record, dataset.read_document(root / record["manifest_rel"], record["manifest_sha256"])


def test_project_crop_api_cancel_restart_freeze_split(workshop, project):
    path, selections, _run_id, raster_sha = project
    task = create_task(workshop, "image_classification", ("品种甲", "品种乙"))
    query = {"path": str(path)}
    route = "/api/v1/cv/datasets/project-source"
    assert workshop.get(route, params=query).status_code == 403
    workshop.app.state.access.grant_source(str(path))
    before = dataset.file_digest(path / "yzpt.db")
    response = workshop.get(route, params=query)
    assert response.is_success, response.text
    assert response.json()["observations"][0]["attributes"] == ["material"]
    body = {"task_id": task["id"], "path": str(path), "project": selections | {
        "class_attribute": "material", "buffer_m": 0.2, "target_gsd_m": 0.4,
    }}
    inspection = workshop.post("/api/v1/cv/datasets:inspect", json=body)
    assert inspection.is_success, inspection.text
    assert inspection.json()["image_count"] == 6
    body["name"] = "含缓冲的分类裁剪"
    cancelled = _submit(workshop, body)
    assert workshop.post(f"/api/v1/cv/jobs/{cancelled}:cancel").is_success
    assert wait_cv_job(workshop, cancelled)["state"] == "cancelled"
    assert not workshop.get(f"/api/v1/cv/tasks/{task['id']}").json()["datasets"]
    restarted = _submit(workshop, body)
    record, manifest = _record(workshop, task, restarted)
    assert record["image_count"] == 6
    assert record["class_counts"] == {"品种甲": 3, "品种乙": 3}
    assert manifest["source"]["raster_sha256"] == raster_sha
    assert manifest["source"]["plot_revision"] == 5
    assert manifest["source"]["observation_date"] == "2026-08-18"
    sample = manifest["images"][0]
    assert set(sample["groups"]) == {"plot", "field", "flight", "group", "date", "gsd", "experiment"}
    assert 0.35 < sample["groups"]["gsd"] < 0.45
    snapshot = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": record["id"]})
    assert snapshot.is_success, snapshot.text
    assert snapshot.json()["data"]["group_keys"] == ["plot", "field", "flight"]
    split = workshop.post("/api/v1/cv/splits", json={"snapshot_id": snapshot.json()["id"], "group_key": "plot"})
    assert split.is_success, split.text
    assert split.json()["data"]["counts"] == {"train": 4, "val": 1, "test": 1}
    assert dataset.file_digest(path / "yzpt.db") == before


@pytest.mark.parametrize("run_index", [0, 1], ids=["phenotyping", "legacy"])
def test_project_tiles_without_labels_and_saved_model_detections(workshop, project, run_index):
    path, selections, run_ids, _raster_sha = project
    run_id = run_ids[run_index]
    workshop.app.state.access.grant_source(str(path))
    task = create_task(workshop, classes=("spike",))
    body = {"task_id": task["id"], "path": str(path), "name": "正射切片", "project": selections | {
        "mode": "orthomosaic_tiles", "tile_extent": "raster", "tile_size": 64, "overlap": 16,
    }}
    record, manifest = _record(workshop, task, _submit(workshop, body))
    assert record["image_count"] == 3
    assert record["group_count"] == 1
    assert [image["window"] for image in manifest["images"]] == [[x, 0, 64, 64] for x in (0, 48, 96)]
    blocked = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": record["id"]})
    assert blocked.status_code == 409 and blocked.json()["code"] == "cv_no_annotations"
    body["project"] = selections | {"detection_run_id": run_id}
    record, manifest = _record(workshop, task, _submit(workshop, body))
    assert record["object_count"] == 6
    assert manifest["source"]["detection"]["run_id"] == run_id
    snapshot = workshop.post("/api/v1/cv/snapshots", json={"dataset_id": record["id"]})
    assert snapshot.is_success, snapshot.text
    root = workshop.app.state.modelops_workspace.require()
    frozen = dataset.read_document(root / snapshot.json()["data"]["path_rel"])
    assert all(obj["source"] == "model" and obj["review"] == "unreviewed"
               for image in frozen["images"] for obj in image["objects"])


@pytest.mark.parametrize(("kind", "task_type", "extension", "annotation"), [
    ("voc", "object_detection", ".xml", """<annotation><filename>图片 样本.png</filename>
     <object><name>穗</name><bndbox><xmin>6</xmin><ymin>6</ymin><xmax>30</xmax>
     <ymax>20</ymax></bndbox></object></annotation>"""),
    ("labelme", "instance_segmentation", ".json", {
        "imagePath": "../images/图片 样本.png", "shapes": [
            {"shape_type": "polygon", "label": "穗", "points": [[5, 5], [30, 5], [30, 20], [5, 20]]}]}),
    ("cvat", "object_detection", ".xml", """<annotations><version>1.1</version>
     <image id="0" name="图片 样本.png" width="64" height="48">
     <box label="穗" xtl="5" ytl="5" xbr="30" ybr="20" /></image></annotations>"""),
    ("label_studio", "image_classification", ".json", [{
        "data": {"image": "/data/upload/1/e2d3c4a5-图片%20样本.png"},
        "annotations": [{"result": [{"type": "choices", "value": {"choices": ["穗"]}}]}]}]),
    ("label_studio", "semantic_segmentation", ".json", [{
        "data": {"image": "图片 样本.png"}, "annotations": [{"result": [
            {"type": "polygonlabels", "value": {"polygonlabels": ["穗"],
                                                "points": [[5, 5], [40, 5], [40, 40], [5, 40]]}}]}]}]),
    ("label_studio", "object_detection", ".json", [{
        "data": {"image": "图片 样本.png"}, "annotations": [{"result": [
            {"type": "rectanglelabels", "value": {"rectanglelabels": ["穗"],
                                                  "x": 10, "y": 10, "width": 40, "height": 40}}]}]}]),
])
def test_local_annotations_detect_inspect_import(tmp_path, kind, task_type, extension, annotation):
    root = tmp_path / "本地 标注"
    picture(root / "images" / "图片 样本.png")
    annotations = root / "annotations"
    annotations.mkdir()
    payload = annotation if isinstance(annotation, str) else json.dumps(annotation, ensure_ascii=False)
    (annotations / f"标注 文件{extension}").write_text(payload, "utf-8")
    preflight = dataset.inspect_source(root, task_type)
    assert preflight["detected_format"] == kind
    assert preflight["compatible"] and preflight["matched_pair_count"] == 1
    manifest, revision = dataset.import_dataset(tmp_path / "workshop", root, task_type=task_type)
    assert manifest["format"] == kind and manifest["classes"] == ["穗"]
    snapshot = dataset.snapshot_document(manifest, revision, {})
    assert dataset.summarize(snapshot)["object_count"] == 1
    if kind == "voc":
        assert snapshot["images"][0]["objects"][0]["bbox"] == [5, 5, 25, 15]
    if task_type == "semantic_segmentation":
        assert snapshot["images"][0]["mask"]["encoding"] == "class_index_png"


def test_label_studio_rgba_brush_rle():
    # Eight RGBA bytes, one repeated run, then one literal alpha byte.
    bitstream = f"{8:032b}{7:05b}{2:04b}{3:04b}{7:04b}{15:04b}" + "10011000000000" + "00000011111111"
    bitstream += "0" * (-len(bitstream) % 8)
    raw = list(int(bitstream[index:index + 8], 2) for index in range(0, len(bitstream), 8))
    assert _decode_rle(raw, 2, 1).tolist() == [[0, 255]]
    with pytest.raises(ValueError):
        _decode_rle(raw[:-1], 2, 1)


def test_embedded_labelme_image(tmp_path):
    source = tmp_path / "内嵌 标注"
    image = tmp_path / "not-in-source.png"
    picture(image)
    source.mkdir()
    (source / "图片.json").write_text(json.dumps({
        "imagePath": "图片.png", "imageData": base64.b64encode(image.read_bytes()).decode(),
        "shapes": [{"shape_type": "rectangle", "label": "穗", "points": [[4, 5], [20, 25]]}],
    }), "utf-8")
    preflight = dataset.inspect_source(source, "object_detection")
    assert preflight["matched_pair_count"] == 1
    manifest, labels = dataset.import_dataset(tmp_path / "workshop", source, task_type="object_detection")
    assert manifest["images"][0]["file"] == "图片.png"
    assert labels["items"][0]["objects"][0]["bbox"] == [4, 5, 16, 20]
    assert not (source / "图片.png").exists()


def test_hub_detection_and_indexed_mask_rows(tmp_path):
    picture(tmp_path / "image.png", (24, 24))
    labels = np.zeros((24, 24), dtype=np.uint8)
    labels[2:10, 4:10] = 1
    labels[12:20, 11:21] = 2
    labels[15, 15] = 0
    Image.fromarray(labels).save(tmp_path / "mask.png")
    mask = hub_dataset._sample(tmp_path, {"image": "image.png", "annotation": "mask.png"},
                               "validation", "semantic_segmentation", ["leaf", "spike"], None)
    assert mask.groups["source_split"] == "val"
    assert {item["class_id"] for item in mask.objects} == {0, 1}
    np.testing.assert_array_equal(mask.mask, labels)
    detection = hub_dataset._sample(tmp_path, {"image": "image.png", "annotation": {
        "bbox": [[2, 3, 8, 7]], "category": [1]}}, "test", "object_detection", ["leaf", "spike"], "category")
    assert detection.objects[0]["bbox"] == [2, 3, 8, 7]
    assert detection.objects[0]["class_id"] == 1


def test_classification_metrics_use_only_explicit_test_inputs(monkeypatch):
    observations = []

    class Classifier:
        def predict(self, path, **options):
            observations.append(path)
            assert options["device"] == "cpu"
            return [SimpleNamespace(probs=SimpleNamespace(top1=0, top5=[0, 1]))]

    monkeypatch.delenv("YZPT_CANCEL_FILE", raising=False)
    scores, sample = _classification_metrics(
        Classifier(), [{"path": "test/a.png", "label": 0}, {"path": "test/b.png", "label": 1}],
        size=128, device="cpu", start=0.1, interval=0.35, message="test", limit=1,
    )
    assert observations == ["test/a.png", "test/b.png"]
    assert scores == {"top1": 0.5, "top5": 1.0}
    assert sample == 1.0


@pytest.mark.parametrize(("task_type", "feature", "expected"), [
    ("image_classification", {"name": "label", "dtype": {"class_label": {"names": {"0": "leaf"}}}}, ["leaf"]),
    ("object_detection", {"name": "objects", "sequence": [
        {"name": "bbox", "sequence": "float32"},
        {"name": "category", "dtype": {"class_label": {"names": ["leaf"]}}},
    ]}, ["leaf"]),
    ("semantic_segmentation", {"name": "mask", "dtype": "image"}, []),
])
def test_hub_pinned_schema_preflight(tmp_path, monkeypatch, task_type, feature, expected):
    pinned = "a" * 40
    readme = tmp_path / "README.md"
    readme.write_text("---\n" + json.dumps({"dataset_info": {
        "features": [{"name": "image", "dtype": "image"}, feature],
        "splits": [{"name": "train", "num_examples": 12}],
    }}) + "\n---\n", "utf-8")
    monkeypatch.setattr(hub, "dataset_info", lambda *_: SimpleNamespace(
        id="examples/data", sha=pinned, siblings=[
            SimpleNamespace(rfilename="README.md", size=readme.stat().st_size),
            SimpleNamespace(rfilename="data/train-00000-of-00001.parquet"),
        ],
    ))
    monkeypatch.setattr(hub, "download_dataset_file", lambda *_: SimpleNamespace(
        path=str(readme), sha256=dataset.file_digest(readme)))
    request = HubDatasetSource(repo_id="examples/data", revision="main", limit=5)
    result = hub_dataset.inspect(Settings(tmp_path), request, task_type)
    assert (result["pinned_revision"], result["classes"], result["image_count"]) == (pinned, expected, 5)
    with pytest.raises(UserError, match="image 列"):
        readme.write_text("---\ndataset_info: {features: []}\n---\n", "utf-8")
        hub_dataset.inspect(Settings(tmp_path), request, task_type)
