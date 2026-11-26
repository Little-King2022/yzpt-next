from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from scipy.ndimage import zoom
from shapely.geometry import box, mapping

from app.core import UserError
from app.legacy_models import run
from app.legacy_models.catalog import ALGORITHMS, catalog
from app.legacy_models.inference import RuntimeModel, classification_tensor, decode, nms
from app.legacy_models.lodging import grayscale_threshold
from app.legacy_models.schemas import LegacyModelRequest
from app.model_library import resolve, scan
from app.phenotyping.schemas import MeasurementView
from app.plots import Plots
from app.schemas import PlotSave
from app.services.legacy_models import prepare, publish, submit


def test_class_aware_detection_and_objectness():
    output = np.array([[[100, 100], [100, 100], [20, 20], [20, 20], [.9, .1], [.1, .8]]], dtype="float32")
    rows = decode(output, ["disease", "normal"], 1, 0, 0, 640, 640, .25)
    assert len(rows) == 2
    assert {item["class_name"] for item in nms(rows, .25, .5)} == {"disease", "normal"}
    rows.append(rows[0] | {"confidence": .7})
    assert len(nms(rows, .25, .5)) == 2
    old_format = np.array([[[100], [100], [20], [20], [.5], [.8], [.2]]], dtype="float32")
    assert decode(old_format, ["one", "two"], 1, 0, 0, 640, 640, .45) == []


def test_classification_preprocessing_and_invalid_output():
    image = np.full((64, 96, 3), 128, dtype="uint8")
    tensor = classification_tensor(image, {"type": "resize", "size": 512,
        "mean": [.485, .456, .406], "std": [.229, .224, .225]})
    assert tensor.shape == (1, 3, 512, 512)
    assert tensor[0, 0, 0, 0] == pytest.approx((128 / 255 - .485) / .229, abs=1e-6)
    assert classification_tensor(image, {"type": "resize_shorter_center_crop", "size": 224}).shape == (1, 3, 224, 224)
    with pytest.raises(UserError):
        decode(np.zeros((1, 85, 20)), ["one"], 1, 0, 0, 640, 640, .25)


def test_lodging_matches_legacy_numeric_core():
    image = np.arange(8 * 8 * 3, dtype="uint8").reshape(8, 8, 3)
    gray = .2989 * image[:, :, 0] + .5870 * image[:, :, 1] + .1140 * image[:, :, 2]
    downsampled = gray[0:-1:2, 0:-1:2].astype("float32")
    expected = np.zeros_like(downsampled)
    for row in range(len(downsampled) - 1):
        for col in range(downsampled.shape[1] - 1):
            expected[row + 1, col + 1] = np.median(downsampled[row:row + 2, col:col + 2])
    expected = zoom(expected, (2, 2), order=1)
    result, valid, method = grayscale_threshold(image, np.ones((8, 8), dtype=bool))
    np.testing.assert_array_equal(result, (expected > expected.mean()).astype("uint8"))
    assert valid.all()
    assert method["threshold"] == pytest.approx(float(expected.mean()))


@pytest.fixture
def source(client, observation):
    workspace = client.app.state.workspace
    path = workspace.require() / "rasters" / "中文 模型输入.tif"
    with rasterio.open(path, "w", driver="GTiff", width=96, height=64, count=3,
        dtype="uint8", crs="EPSG:32650", transform=from_origin(500000, 3300000, .02, .02)) as target:
        rng = np.random.default_rng(3)
        target.write(rng.integers(30, 220, (3, 64, 96), dtype="uint8"))
    dataset = workspace.add("dataset", {"kind": "raster", "name": "模型小样",
        "path_rel": path.relative_to(workspace.require()).as_posix(), "meta": {"data_role": "rgb",
        "bands": [{"index": 1, "role": "red"}, {"index": 2, "role": "green"}, {"index": 3, "role": "blue"}]}},
        observation["observation"]["id"])
    plots = Plots(workspace)
    plots.save(PlotSave(observation_id=observation["observation"]["id"], field_id=observation["field"]["id"],
        revision=0, crs="EPSG:32650", features=[{"geometry": mapping(box(500000.1, 3299998.8, 500001.8, 3299999.9))}]))
    return workspace, plots, dataset, observation, path


def test_lodging_publish_and_revision_guard(source):
    workspace, plots, dataset, observation, path = source
    body = LegacyModelRequest(observation_id=observation["observation"]["id"], dataset_id=dataset["id"], algorithm="lodging")
    before = path.read_bytes()
    params = prepare(workspace, plots, body) | {"_job_id": "legacy-lodging-test"}
    output = run(workspace.require(), params, lambda *_: None)
    assert path.read_bytes() == before
    row = output["measurements"][0]
    assert 0 <= row["value"] <= 100
    assert row["severity"] is None
    assert "legacy_heuristic_unvalidated" in row["qc"]
    MeasurementView.model_validate(row)
    assert output["datasets"][0]["meta"]["data_role"] == "legacy_heuristic_mask"
    with workspace.session() as session:
        publish(workspace, session, "legacy-lodging-test", {}, output)
    assert len(workspace.list("trait_measurement")) == 1
    with pytest.raises(UserError) as error:
        submit(workspace, None, plots, body, plot_revision=0)
    assert error.value.code == "revision_conflict"


@pytest.mark.parametrize("algorithm", [key for key, item in ALGORITHMS.items() if item["model_id"]])
def test_bundled_model_ort_smoke_and_manifest(algorithm):
    entry = ALGORITHMS[algorithm]
    model = resolve(entry["model_id"])
    assert model.task == entry["task"]
    assert model.id not in {item.id for item in scan()}
    runtime = RuntimeModel({"model_id": model.id, "_model": model.model_dump()})
    size = model.input_size[0]
    result = runtime.session.run(None, {runtime.input: np.full((1, 3, size, size), .3, dtype="float32")})[0]
    assert np.isfinite(result).all()
    assert runtime.session.get_providers() == ["CPUExecutionProvider"]
    assert model.provenance["parity"]["np_allclose_rtol_1e-3_atol_1e-3"]
    assert model.provenance["export_versions"]["onnx"] == "1.17.0"
    if entry["output_kind"] == "classification":
        label, probabilities, _ = runtime.classify(np.full((64, 96, 3), 128, dtype="uint8"))
        assert label in model.classes
        assert sum(item["probability"] for item in probabilities) == pytest.approx(1, abs=1e-6)


def test_catalog_and_model_task_guard(source):
    workspace, plots, dataset, observation, _ = source
    assert len(catalog()) == 7
    assert all(item["available"] for item in catalog() if item["id"] != "semantic_coverage")
    body = LegacyModelRequest(observation_id=observation["observation"]["id"], dataset_id=dataset["id"],
                              algorithm="tiller_count", model_id="phenology-yolo-cls-v1")
    with pytest.raises(UserError) as error:
        prepare(workspace, plots, body)
    assert error.value.code == "model_task_mismatch"
