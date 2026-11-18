from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box, mapping

from app.analysis import run_analysis
from app.analysis.schemas import AnalysisRequest
from app.analysis.statistics import calculate
from app.core import UserError, now
from app.db import Entity
from app.phenotyping import run
from app.phenotyping.detection import PanicleDetector, decode, letterbox
from app.phenotyping.kernel import summarize_plot
from app.phenotyping.schemas import MeasurementRequest, RecipeReplayRequest
from app.services.analysis import prepare_analysis
from app.services.phenotyping import (
    list_measurements,
    list_recipes,
    prepare_measurement,
    publish_measurements,
    replay_recipe,
    save_recipe,
    submit_measurement,
)


def write_rgb(path: Path, data: np.ndarray) -> None:
    with rasterio.open(path, "w", driver="GTiff", count=data.shape[0], width=data.shape[2],
                       height=data.shape[1], dtype="uint16", crs="EPSG:32650", nodata=0,
                       transform=from_origin(500000, 3300000, 1, 1)) as destination:
        destination.write(data)


def parameters(**changes) -> dict:
    return {"algorithms": ["coverage", "exg"], "band_map": {"red": 1, "green": 2, "blue": 3},
            "threshold": 0, "min_valid_pixels": 10, "shadow_threshold": 0, "zonal_band": 1,
            **changes}


def feature():
    return {"type": "Feature", "id": "plot-1", "geometry": mapping(box(
        500000, 3299996, 500004, 3300000)),
        "properties": {"plot_code": "320682RGT01F01P001", "variety": "测试品种"}}


def test_rgb_numeric_denominator_and_nodata(tmp_path):
    path = tmp_path / "中文 RGB.tif"
    data = np.tile(np.array([30, 10, 10], dtype="uint16")[:, None, None], (1, 4, 4))
    data[:, :2] = np.array([10, 30, 10])[:, None, None]
    data[:, 0, 0] = 0
    write_rgb(path, data)
    with rasterio.open(path) as source:
        output = summarize_plot(source, feature(), "EPSG:32650", parameters())
    assert output["coverage"]["count"] == 15
    assert output["coverage"]["vegetation_pixel_count"] == 7
    assert output["coverage"]["mean"] == pytest.approx(100 * 7 / 15)
    assert output["exg"]["mean"] == pytest.approx((7 * 0.8 - 8 * 0.4) / 15)
    assert output["coverage"]["qc"] == []


def test_missing_is_distinct_from_valid_zero_coverage(tmp_path):
    path = tmp_path / "无效.tif"
    write_rgb(path, np.zeros((3, 4, 4), dtype="uint16"))
    with rasterio.open(path) as source:
        output = summarize_plot(source, feature(), "EPSG:32650", parameters())
    assert output["coverage"]["mean"] is None
    assert "no_valid_pixels" in output["coverage"]["qc"]
    data = np.tile(np.array([30, 10, 10], dtype="uint16")[:, None, None], (1, 4, 4))
    write_rgb(path, data)
    with rasterio.open(path) as source:
        output = summarize_plot(source, feature(), "EPSG:32650", parameters())
    assert output["coverage"]["mean"] == 0
    assert output["coverage"]["count"] == 16
    assert output["coverage"]["vegetation_pixel_count"] == 0


def test_outside_and_denominator_zero(tmp_path):
    path = tmp_path / "指标.tif"
    write_rgb(path, np.tile(np.array([10, 20, 30], dtype="uint16")[:, None, None], (1, 4, 4)))
    with rasterio.open(path) as source:
        output = summarize_plot(source, feature(), "EPSG:32650", parameters(algorithms=["vari"]))
        assert output["vari"]["mean"] is None
        partial = feature() | {"geometry": mapping(box(499998, 3299996, 500002, 3300000))}
        output = summarize_plot(source, partial, "EPSG:32650", parameters())
        assert "partial_raster_coverage" in output["coverage"]["qc"]
        outside = feature() | {"geometry": mapping(box(0, 0, 1, 1))}
        output = summarize_plot(source, outside, "EPSG:32650", parameters())
    assert output["coverage"]["qc"] == ["outside_raster"]


@pytest.fixture
def measurement_source(client, observation):
    workspace = client.app.state.workspace
    path = workspace.require() / "rasters" / "中文 计算输入.tif"
    data = np.tile(np.array([10, 30, 10], dtype="uint16")[:, None, None], (1, 4, 4))
    write_rgb(path, data)
    dataset = workspace.add("dataset", {"kind": "raster", "name": "RGB", "path_rel":
        path.relative_to(workspace.require()).as_posix(), "meta": {"count": 3, "bands": [
            {"index": 1, "role": "red"}, {"index": 2, "role": "green"},
            {"index": 3, "role": "blue"}]}}, observation["observation"]["id"])
    collection = {"type": "FeatureCollection", "crs": "EPSG:32650", "revision": 0,
                  "features": [feature()]}
    plots = SimpleNamespace(collection=lambda _: collection, revision=lambda _: 0)
    request = MeasurementRequest(observation_id=observation["observation"]["id"],
                                 dataset_id=dataset["id"])
    return workspace, dataset, plots, request, path


def test_missing_nir_and_wrong_data_role(measurement_source):
    workspace, dataset, plots, request, _ = measurement_source
    with pytest.raises(UserError, match="nir"):
        prepare_measurement(workspace, plots, request.model_copy(update={"algorithms": ["ndvi"]}))
    with pytest.raises(UserError) as error:
        prepare_measurement(workspace, plots, request.model_copy(update={
            "algorithms": ["ndvi"], "band_map": {"nir": 3, "red": 1}}))
    assert error.value.code == "band_role_conflict"
    workspace.update("dataset", dataset["id"], {"meta": dataset["data"]["meta"] | {"data_role": "dsm"}})
    with pytest.raises(UserError) as error:
        prepare_measurement(workspace, plots, request)
    assert error.value.code == "invalid_spectral_input"


def test_compute_publish_recipe_and_rebind(measurement_source):
    workspace, dataset, plots, request, original = measurement_source
    before = original.read_bytes()
    params = prepare_measurement(workspace, plots, request) | {"_job_id": "numeric-job"}
    output = run(workspace.require(), params, lambda *_: None)
    assert original.read_bytes() == before
    assert output["measurements"][0]["value"] == 100
    assert len(output["datasets"]) == 1
    for temporary, final in output["staged"].items():
        target = workspace.require() / final
        target.parent.mkdir(parents=True, exist_ok=True)
        (workspace.require() / temporary).replace(target)
    with workspace.session() as session:
        publish_measurements(workspace, session, "numeric-job", {}, output)
        publish_measurements(workspace, session, "numeric-job", {}, output)
    rows = list_measurements(workspace, request.observation_id)
    assert len(rows) == 2
    assert rows[0]["input_sha256"] == output["algorithm_run"]["input_snapshot"]["sha256"]
    assert output["algorithm_run"]["definitions"]["exg_population"].startswith("all valid")
    workspace.add("job", {"type": "phenotyping", "state": "succeeded", "result": output},
                  identifier="numeric-job")
    recipe = save_recipe(workspace, "numeric-job", "覆盖度标准方法")
    assert save_recipe(workspace, "numeric-job", "覆盖度标准方法") == recipe
    assert list_recipes(workspace)[0] == recipe
    assert "dataset_id" not in recipe["params"]
    captured = []
    jobs = SimpleNamespace(submit=lambda *args, **kwargs: captured.append((args, kwargs)) or {"id": "new-job"})
    replay_recipe(workspace, jobs, plots, recipe["id"], RecipeReplayRequest(
        observation_id=request.observation_id, dataset_id=dataset["id"]))
    assert captured[0][0][0] == "phenotyping"
    assert captured[0][0][2]["dataset_id"] == dataset["id"]
    with rasterio.open(workspace.require() / output["datasets"][0]["path_rel"]) as source:
        assert source.count == 2
        assert source.descriptions == ("coverage", "exg")
        assert source.tags(ns="IMAGE_STRUCTURE")["LAYOUT"] == "COG"
        assert source.read(1)[0, 0] == 1
        assert source.read(2)[0, 0] == pytest.approx(0.8)


def test_revision_guards_and_mutated_source(measurement_source):
    workspace, _, plots, request, original = measurement_source
    jobs = SimpleNamespace(submit=lambda *args, **kwargs: pytest.fail("must not submit"))
    with pytest.raises(UserError) as error:
        submit_measurement(workspace, jobs, plots, request, plot_revision=1)
    assert error.value.code == "revision_conflict"
    params = prepare_measurement(workspace, plots, request) | {"_job_id": "changed"}
    with original.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(UserError) as error:
        run(workspace.require(), params, lambda *_: None)
    assert error.value.code == "input_changed"


def test_evidence_is_limited_to_selected_plot_extent(measurement_source):
    workspace, _, plots, request, original = measurement_source
    write_rgb(original, np.tile(np.array([10, 30, 10], dtype="uint16")[:, None, None], (1, 8, 8)))
    params = prepare_measurement(workspace, plots, request) | {"_job_id": "cropped-evidence"}
    output = run(workspace.require(), params, lambda *_: None)
    raster_path = output["datasets"][0]["path_rel"]
    temporary = next(path for path, target in output["staged"].items() if target == raster_path)
    with rasterio.open(workspace.require() / temporary) as evidence:
        assert evidence.width == evidence.height == 4
        assert evidence.bounds.left == 500000
        assert evidence.bounds.top == 3300000
    assert output["measurements"][0]["count"] == 16


def test_stale_geometry_flag_and_latest(measurement_source):
    workspace, _, _, request, _ = measurement_source
    data = {"id": "old", "observation_id": request.observation_id, "experiment_id": "experiment",
            "plot_revision": 0, "dataset_id": request.dataset_id, "plot_code": "P1",
            "trait": "exg", "qc": [], "value": 0.2}
    with workspace.session() as session:
        for identifier in ("old", "old-other", "new"):
            session.add(Entity(id=identifier, kind="trait_measurement", parent_id=request.observation_id,
                               name="ExG", data=data | {"id": identifier,
                                   "plot_code": "P2" if identifier == "old-other" else "P1",
                                   "job_id": "old" if identifier == "old-other" else identifier},
                               created_at=now(), updated_at=now()))
    workspace.update("observation", request.observation_id, {"plot_revision": 1})
    rows = list_measurements(workspace, request.observation_id)
    assert len(rows) == 1
    assert rows[0]["id"] == "new"
    assert rows[0]["qc"] == ["stale_geometry"]


def test_panicle_letterbox_decode_and_nms():
    blob, ratio, dx, dy = letterbox(np.zeros((320, 640, 3), dtype="uint8"))
    assert blob.shape == (1, 3, 640, 640)
    assert (ratio, dx, dy) == (1, 0, 160)
    predictions = np.array([[[160, 160, 400], [320, 320, 50], [100, 100, 20],
                             [100, 100, 20], [0.9, 0.8, 0.9]]], dtype="float32")
    # The first two overlap; the third is entirely inside letterbox padding.
    detections = decode(predictions, ratio, dx, dy, 640, 320, 0.1, 0.5)
    assert len(detections) == 1
    assert detections[0][0] == pytest.approx([110, 110, 100, 100])
    with pytest.raises(UserError):
        decode(np.zeros((1, 85, 10)), 1, 0, 0, 640, 640, 0.1, 0.5)


def fake_detector(outputs):
    detector = object.__new__(PanicleDetector)
    detector.params = parameters(detection_confidence=0.1, detection_iou=0.5)
    detector.model = {"id": "test-panicle", "version": "1", "sha256": "test"}
    detector.input_name = "images"
    iterator = iter(outputs)
    detector.session = SimpleNamespace(run=lambda *_: [next(iterator)])
    return detector


def test_panicle_polygon_center_and_valid_zero(tmp_path):
    path = tmp_path / "检测.tif"
    with rasterio.open(path, "w", driver="GTiff", count=3, width=640, height=640,
                       dtype="uint8", crs="EPSG:32650", transform=from_origin(0, 640, 1, 1)) as dst:
        dst.write(np.full((3, 640, 640), 100, dtype="uint8"))
    triangle = {"id": "triangle", "geometry": {"type": "Polygon", "coordinates": [
        [[0, 640], [640, 640], [0, 0], [0, 640]]]}, "properties": {"plot_code": "P1"}}
    predictions = np.array([[[100, 500], [100, 500], [20, 20], [20, 20], [0.9, 0.9]]],
                           dtype="float32")
    with rasterio.open(path) as source:
        stats, boxes = fake_detector([predictions]).plot(source, triangle, "EPSG:32650", lambda *_: None)
        zero, empty = fake_detector([np.zeros((1, 5, 1), dtype="float32")]).plot(
            source, triangle, "EPSG:32650", lambda *_: None)
    assert stats["mean"] == 1
    assert len(boxes) == 1
    assert "agricultural_accuracy_unverified" in stats["qc"]
    assert zero["mean"] == 0
    assert zero["valid_pixel_count"] > 0
    assert empty == []


def test_panicle_overlapping_tiles_do_not_duplicate(tmp_path):
    path = tmp_path / "重叠检测.tif"
    with rasterio.open(path, "w", driver="GTiff", count=3, width=800, height=320,
                       dtype="uint8", crs="EPSG:32650", transform=from_origin(0, 320, 1, 1)) as dst:
        dst.write(np.full((3, 320, 800), 100, dtype="uint8"))
    plot = {"id": "wide", "geometry": mapping(box(0, 0, 800, 320)),
            "properties": {"plot_code": "P1"}}
    first = np.array([[[400], [320], [40], [40], [0.9]]], dtype="float32")
    second = np.array([[[240], [320], [40], [40], [0.8]]], dtype="float32")
    with rasterio.open(path) as source:
        stats, boxes = fake_detector([first, second]).plot(source, plot, "EPSG:32650", lambda *_: None)
    assert stats["mean"] == 1
    assert len(boxes) == 1
    assert stats["valid_pixel_count"] == 800 * 320


def test_bundled_panicle_onnx_cpu_smoke():
    detector = PanicleDetector(parameters(detection_model_id="panicle-yolo-detect-v1",
                                         detection_confidence=0.1, detection_iou=0.5))
    output = detector.session.run(None, {detector.input_name: np.full(
        (1, 3, 640, 640), 0.5, dtype="float32")})[0]
    assert output.shape == (1, 5, 8400)
    assert np.isfinite(output).all()
    assert detector.session.get_providers() == ["CPUExecutionProvider"]
    assert detector.model["sha256"] == "edc72228c6746f16af81b7e094694129d7a99205b1cf64f4ee8b5f86b4a154d2"


def test_custom_band_formula_compute_and_provenance(measurement_source):
    workspace, _, plots, request, _ = measurement_source
    request = request.model_copy(update={"algorithms": ["band_math"],
        "expression": "(b2 - b1) / (b2 + b1)", "expression_name": "差异指数",
        "expression_unit": "1", "formula_source": ""})
    params = prepare_measurement(workspace, plots, request) | {"_job_id": "band-formula"}
    output = run(workspace.require(), params, lambda *_: None)
    measured = output["measurements"][0]
    assert measured["value"] == pytest.approx(0.5)
    assert measured["trait_label"] == "差异指数"
    assert "custom_formula_unvalidated" in measured["qc"]
    assert output["algorithm_run"]["definitions"]["band_math"]["expression"] == request.expression
    assert output["datasets"][0]["meta"]["bands"][0]["name"] == "差异指数"


def test_same_name_formulas_and_whole_job_versions_remain_selectable(measurement_source):
    workspace, _, plots, request, _ = measurement_source
    for job_id, expression, source in [
        ("first", "b2 - b1", "A"),
        ("second", "b2 + b1", "A"),
        ("recompute", " b2-b1 ", "A"),
        ("different-method", "b2-b1", "B"),
    ]:
        body = request.model_copy(update={"algorithms": ["band_math"], "expression": expression,
                                          "formula_source": source})
        params = prepare_measurement(workspace, plots, body) | {"_job_id": job_id}
        output = run(workspace.require(), params, lambda *_: None)
        with workspace.session() as session:
            publish_measurements(workspace, session, job_id, {}, output)
    latest = list_measurements(workspace, request.observation_id)
    assert [row["job_id"] for row in latest] == ["second", "recompute", "different-method"]
    assert len({row["variable_id"] for row in latest}) == 2
    assert len({row["method_signature"] for row in latest}) == 3
    assert len({row["trait_label"] for row in latest}) == 1
    keys = [row["analysis_key"] for row in latest[:2]]
    request = AnalysisRequest(kind="correlation", observation_ids=[request.observation_id], traits=keys)
    prepared = prepare_analysis(workspace, request)
    snapshot = prepared["_snapshot"]
    assert calculate(request, snapshot["measurements"], snapshot["observations"]).traits == keys
    analysis = run_analysis(workspace.require(), prepared | {"_job_id": "compare-formulas"},
                            lambda *_: None)["analysis"]
    assert len(set(analysis["result"]["trait_labels"].values())) == 2
    with pytest.raises(UserError) as error:
        prepare_analysis(workspace, request.model_copy(update={"traits": ["band_math", "exg"]}))
    assert error.value.code == "ambiguous_measurement_method"
