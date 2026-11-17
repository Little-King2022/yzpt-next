from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely.geometry import box, mapping

from app.core import UserError
from app.plots import Plots
from app.raster_regression import run
from app.raster_regression.learning import assign_groups
from app.raster_regression.runner import sample_factors
from app.raster_regression.schemas import RasterRegressionRequest
from app.services.raster_regression import factor_definition, prepare_regression, publish_regression


@pytest.fixture
def source(client, observation):
    workspace = client.app.state.workspace
    root = workspace.require()
    values = np.tile(np.arange(1, 21, dtype="float32"), (20, 1))
    values[0, 0] = -9999
    path = root / "rasters" / "中文 因子.tif"
    with rasterio.open(path, "w", driver="GTiff", width=20, height=20, count=2,
        dtype="float32", crs="EPSG:32650", transform=from_origin(500000, 3300000, 1, 1),
        nodata=-9999) as destination:
        destination.write(values, 1)
        destination.write(np.where(values == -9999, -9999, values * 2), 2)
    dataset = workspace.add("dataset", {"name": "数字因子", "kind": "raster", "path_rel": "rasters/中文 因子.tif",
        "meta": {"data_role": "reflectance", "bands": [{"index": 1, "role": "red", "unit": "1"},
        {"index": 2, "role": "green", "unit": "1"}]}},
        parent_id=observation["observation"]["id"])
    table_path = root / "tables" / "中文 样本.csv"
    transformer = Transformer.from_crs("EPSG:32650", "EPSG:4326", always_xy=True)
    with table_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["lon", "lat", "response", "plot", "split"])
        for index, column in enumerate([1, 3, 5, 7, 9, 11]):
            longitude, latitude = transformer.transform(500000 + column + 0.5, 3299990.5)
            writer.writerow([longitude, latitude, 2 * (column + 1) + 5, f"P{index}",
                "train" if index < 4 else "validation"])
    request = RasterRegressionRequest(observation_id=observation["observation"]["id"],
        factors=[{"dataset_id": dataset["id"], "band": 1, "name": "red"}],
        samples={"kind": "csv", "csv_path": str(table_path), "response_field": "response",
            "x_field": "lon", "y_field": "lat", "crs": "EPSG:4326", "group_field": "plot",
            "split_field": "split"}, split_mode="explicit_holdout", grouping="source",
        response_unit="kg/ha")
    return SimpleNamespace(workspace=workspace, root=root, dataset=dataset, request=request,
                           path=path, sample_path=table_path, plots=Plots(workspace))


def parameters(source, **updates):
    body = source.request.model_copy(update=updates)
    return prepare_regression(source.workspace, source.plots, body) | {"_job_id": "regression-test"}


def test_real_crs_sampling_independent_metrics_and_complete_cog(source):
    payload = run(source.root, parameters(source), lambda *_: None)
    view = payload["raster_regression"]
    assert view["train_metrics"]["n"] == 4
    assert view["validation_metrics"]["n"] == 2
    assert view["validation_metrics"]["r2"] == pytest.approx(1)
    assert view["validation_metrics"]["rmse"] == pytest.approx(0, abs=1e-9)
    assert view["model"]["coefficients"] == pytest.approx([2])
    assert view["model"]["intercept"] == pytest.approx(5)
    assert view["prediction_pixel_count"] == 399
    assert view["extrapolation_pixel_count"] > 0
    dataset = payload["datasets"][0]
    staged = next(temporary for temporary, final in payload["staged"].items() if final == dataset["path_rel"])
    with rasterio.open(source.root / staged) as result:
        assert result.width == result.height == 20
        assert result.units == ("kg/ha",)
        assert result.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") == "COG"
        values = result.read(1, masked=True)
        assert values.mask[0, 0]
        assert values[5, 5] == pytest.approx(17)
        assert values[19, 19] == pytest.approx(45)
    assert len(view["input_snapshot"]["factors"][0]["sha256"]) == 64
    assert view["model"]["training_groups"] == ["P0", "P1", "P2", "P3"]
    assert all(Path(source.root / path).is_file() for path in payload["staged"])
    with source.workspace.session() as session:
        publish_regression(source.workspace, session, "regression-test", {}, payload)
    reused = source.request.model_copy(update={"samples": None,
        "reuse_model_id": view["id"]})
    replay = prepare_regression(source.workspace, source.plots, reused) | {"_job_id": "replay-test"}
    replayed = run(source.root, replay, lambda *_: None)["raster_regression"]
    assert replayed["validation_metrics"] is None
    assert replayed["model"]["coefficients"] == pytest.approx([2])


def test_factor_mutation_is_rejected_before_computation(source):
    params = parameters(source)
    with rasterio.open(source.path, "r+") as destination:
        destination.update_tags(changed="true")
    with pytest.raises(UserError) as error:
        run(source.root, params, lambda *_: None)
    assert error.value.code == "regression_input_changed"


def test_duplicate_coordinates_and_group_leakage_are_rejected(source):
    original = source.sample_path.read_text("utf-8-sig")
    source.sample_path.write_text(original + original.splitlines()[1] + "\n", encoding="utf-8-sig")
    with pytest.raises(UserError) as error:
        parameters(source)
    assert error.value.code == "duplicate_samples"
    source.sample_path.write_text(original.replace("P4", "P0"), encoding="utf-8-sig")
    with pytest.raises(UserError) as error:
        run(source.root, parameters(source), lambda *_: None)
    assert error.value.code == "sample_group_leakage"


def test_collinear_factors_reject_linear_but_ridge_is_explicit(source):
    factors = [source.request.factors[0], {"dataset_id": source.dataset["id"], "band": 2, "name": "green"}]
    body = RasterRegressionRequest.model_validate(source.request.model_dump() | {"factors": factors})
    params = prepare_regression(source.workspace, source.plots, body) | {"_job_id": "collinear"}
    with pytest.raises(UserError) as error:
        run(source.root, params, lambda *_: None)
    assert error.value.code == "collinear_regression_factors"
    params["request"]["method"] = "ridge"
    payload = run(source.root, params, lambda *_: None)
    assert payload["raster_regression"]["validation_metrics"]["n"] == 2
    assert any("共线性" in item for item in payload["raster_regression"]["warnings"])


def test_frozen_csv_and_reuse_semantics_are_not_silent_aliases(source):
    params = parameters(source)
    source.sample_path.write_text("changed", encoding="utf-8")
    payload = run(source.root, params, lambda *_: None)
    assert payload["raster_regression"]["validation_metrics"]["r2"] == pytest.approx(1)
    with source.workspace.session() as session:
        publish_regression(source.workspace, session, "regression-test", {}, payload)
    reused = RasterRegressionRequest.model_validate(source.request.model_dump() | {
        "samples": None, "reuse_model_id": payload["regression_id"],
        "factors": [{"dataset_id": source.dataset["id"], "band": 1, "name": "misleading"}]})
    with pytest.raises(UserError) as error:
        prepare_regression(source.workspace, source.plots, reused)
    assert error.value.code == "model_factor_mismatch"


def test_polygon_factor_means_share_the_same_valid_population(source):
    with rasterio.open(source.path, "r+") as destination:
        band = destination.read(2)
        band[10, 1] = -9999
        destination.write(band, 2)
    row = {"geometry": mapping(box(500000, 3299989, 500004, 3299990)), "crs": "EPSG:32650"}
    with rasterio.open(source.path) as raster:
        factors = [{"band": band, "semantics": {"scale": 1, "offset": 0}} for band in (1, 2)]
        values, count = sample_factors([raster, raster], factors, raster, row)
    assert count == 3
    assert values == pytest.approx([8 / 3, 16 / 3])


def test_spatial_model_reuses_the_original_grid_origin(source):
    request = source.request.model_copy(update={"grouping": "spatial", "spatial_block_size_m": 100})
    original = [{"longitude": 120, "latitude": 32}, {"longitude": 120.01, "latitude": 32}]
    grouping_crs = assign_groups(original, request)
    external = [{"longitude": 120, "latitude": 32}, {"longitude": 121, "latitude": 33}]
    assign_groups(external, request, grouping_crs=grouping_crs)
    assert external[0]["group"] == original[0]["group"]
    recentered = [{"longitude": 120, "latitude": 32}, {"longitude": 121, "latitude": 33}]
    assign_groups(recentered, request)
    assert recentered[0]["group"] != original[0]["group"]


def test_derived_formula_identity_is_part_of_factor_semantics():
    def dataset(expression):
        return {"data": {"role": "derived", "meta": {"data_role": "phenotype_index",
            "provenance": {"algorithm_version": "1.0.0", "params": {
                "expression": expression, "expression_unit": "1"}}}}}
    assert factor_definition(dataset("b1 + b2")) == factor_definition(dataset("  b1+b2  "))
    assert factor_definition(dataset("b1+b2")) != factor_definition(dataset("b1-b2"))
