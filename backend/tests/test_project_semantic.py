from __future__ import annotations

import asyncio
import json
from hashlib import file_digest
from io import BytesIO

import morecantile
import numpy as np
import onnx
import pytest
import rasterio
from conftest import wait_job
from onnx import TensorProto, helper, numpy_helper
from PIL import Image
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely.geometry import box, mapping

from app import model_library
from app.capabilities.context import AgentDependencies
from app.capabilities.cv_model_ops import cv_bridge_tools
from app.legacy_models.schemas import LegacyModelRequest
from app.legacy_models.semantic import _gsd, _Inference
from app.plots import Plots
from app.schemas import PlotSave

RUN = "/api/v1/phenotyping/legacy-models:run"
COVERAGE = "/api/v1/phenotyping/measurements"
DEFAULTS = "/api/v1/cv/models/defaults"


def semantic_onnx(path, size):
    # Background is a constant logit; the two foreground logits are red and green.
    weights = np.zeros((3, 3, 1, 1), np.float32)
    weights[1, 0, 0, 0] = weights[2, 1, 0, 0] = 1
    graph = helper.make_graph(
        [helper.make_node("Conv", ["images", "weights", "bias"], ["logits"])],
        "rgb_semantic_test",
        [helper.make_tensor_value_info("images", TensorProto.FLOAT, [1, 3, size, size])],
        [helper.make_tensor_value_info("logits", TensorProto.FLOAT, [1, 3, size, size])],
        [
            numpy_helper.from_array(weights, "weights"),
            numpy_helper.from_array(np.array([0.5, 0, 0], dtype=np.float32), "bias"),
        ],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=8)
    onnx.checker.check_model(model)
    onnx.save(model, path)


@pytest.fixture
def registered_model(tmp_path, monkeypatch):
    monkeypatch.setenv("YZPT_CONFIG", str(tmp_path / "临时 配置"))
    directory = tmp_path / "模型 候选"
    directory.mkdir()
    path = directory / "model.onnx"
    semantic_onnx(path, 16)
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    model = model_library.ModelManifest(
        id="coverage-demo-v2",
        name="双类别小模型",
        version="2",
        family="segformer",
        task="semantic_segmentation",
        file=path.name,
        sha256=digest,
        size_bytes=path.stat().st_size,
        source="Project semantic integration test",
        classes=["麦穗", "绿叶"],
        training_gsd_cm=2,
        input_size=[16, 16],
        preprocessing={"size": 16, "output": "semantic_logits"},
    )
    return model_library.register(directory, model)


@pytest.fixture
def rgb(client, observation):
    workspace = client.app.state.workspace
    path = workspace.require() / "rasters" / "中文 正射.tif"
    transform = from_origin(500000, 3300000, 0.01, 0.01)
    raw = np.zeros((3, 24, 272), dtype=np.uint8)
    raw[0, :, :16] = 240
    raw[1, :, 32:60] = 240
    raw[:, :, 60:64] = 254
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=272,
        height=24,
        count=3,
        dtype="uint8",
        nodata=254,
        crs="EPSG:32650",
        transform=transform,
    ) as target:
        target.write(raw)
    obs_id = observation["observation"]["id"]
    dataset = workspace.add(
        "dataset",
        {
            "kind": "raster",
            "name": path.stem,
            "path_rel": "rasters/" + path.name,
            "meta": {
                "data_role": "rgb",
                "bands": [
                    {"index": i + 1, "role": role}
                    for i, role in enumerate(("red", "green", "blue"))
                ],
            },
        },
        obs_id,
    )
    return obs_id, dataset["id"], path


def submit(client, body, key):
    response = client.post(RUN, json=body, headers={"Idempotency-Key": key})
    assert response.status_code == 200, response.text
    job = wait_job(client, response.json()["id"])
    assert job["state"] == "succeeded", job
    return job


def test_semantic_project_job_and_class_tiles(client, observation, rgb, registered_model):
    obs_id, dataset_id, path = rgb
    workspace = client.app.state.workspace
    plots = Plots(workspace)
    features = [
        {"geometry": mapping(box(x0, 3299999.76, x1, 3300000))}
        for x0, x1 in [(500000, 500000.32), (500000.32, 500000.64)]
    ]
    plots.save(
        PlotSave(
            observation_id=obs_id,
            field_id=observation["field"]["id"],
            revision=0,
            crs="EPSG:32650",
            features=features,
        )
    )
    base = {
        "observation_id": obs_id,
        "dataset_id": dataset_id,
        "algorithm": "semantic_coverage",
        "device": "cpu",
    }
    slot = {"slot": "task:semantic_segmentation"}
    model = registered_model
    assert client.post(RUN, json=base).json()["code"] == "model_required"
    wrong = client.post(DEFAULTS, json=slot | {"model_id": "tiller-yolo-detect-v1"})
    assert wrong.json()["code"] == "model_task_mismatch"
    assert client.post(DEFAULTS, json=slot | {"model_id": model.id}).status_code == 200
    catalog = client.get(RUN.split(":")[0]).json()
    entry = next(row for row in catalog if row["id"] == "semantic_coverage")
    assert entry["available"] and entry["model_id"] == model.id

    body = base | {"class_raster": True}
    job = submit(client, body, "semantic-default")
    assert (
        client.post(RUN, json=body, headers={"Idempotency-Key": "semantic-default"}).json()["id"]
        == job["id"]
    )
    rows_response = client.get(COVERAGE, params={"job_id": job["id"]})
    assert rows_response.status_code == 200, rows_response.text
    rows = rows_response.json()
    assert len(rows) == 10
    grouped = {}
    for row in rows:
        grouped.setdefault(row["plot_code"], {})[row["trait"]] = row["value"]
        assert row["plot_revision"] == 1 and row["dataset_id"] == dataset_id
        assert row["model"]["id"] == model.id and row["model"]["version"] == "2"
        assert row["model"]["sha256"] == model.sha256
        assert row["params"]["semantic_sampling"]["resampled"]
        assert row["params"]["semantic_sampling"]["inference_gsd_cm"] == pytest.approx([2, 2])
    first, second = [grouped[code] for code in sorted(grouped)]
    assert first == pytest.approx(
        {
            "semantic_coverage:0": 50,
            "semantic_coverage:1": 50,
            "semantic_coverage:2": 0,
            "semantic_area:1": 0.0384,
            "semantic_area:2": 0,
        }
    )
    assert second == pytest.approx(
        {
            "semantic_coverage:0": 0,
            "semantic_coverage:1": 0,
            "semantic_coverage:2": 100,
            "semantic_area:1": 0,
            "semantic_area:2": 0.0672,
        }
    )
    result = job["result"]
    evidence = json.loads((workspace.require() / result["files"][0]).read_text("utf-8"))
    assert evidence["algorithm_run"]["input_snapshot"]["dataset_id"] == dataset_id
    assert evidence["algorithm_run"]["plot_revision"] == 1
    assert result["summary"]["measurement_count"] == 10
    assert len(result["artifact_ids"]) == 3
    dataset = workspace.get("dataset", result["dataset_ids"][0])["data"]
    assert dataset["meta"]["classes"] == ["背景", "麦穗", "绿叶"]
    assert dataset["meta"]["class_colors"][0] == "#555c68"
    assert dataset["meta"]["provenance"]["model"]["sha256"] == model.sha256
    with (
        rasterio.open(workspace.require() / dataset["path_rel"]) as target,
        rasterio.open(path) as source,
    ):
        assert (target.crs, target.transform, target.shape) == (
            source.crs,
            source.transform,
            source.shape,
        )
        assert target.dtypes == ("uint8",) and target.nodata == 255
        assert target.overviews(1) == [2]
        expected = np.repeat(
            np.array([1] * 16 + [0] * 16 + [2] * 28 + [255] * 212, dtype=np.uint8)[None], 24, axis=0
        )
        np.testing.assert_array_equal(target.read(1), expected)
        palette = [target.colormap(1)[i] for i in (0, 1, 2)]
    lon, lat = Transformer.from_crs("EPSG:32650", "EPSG:4326", always_xy=True).transform(
        500000.24, 3299999.88
    )
    tile = morecantile.tms.get("WebMercatorQuad").tile(lon, lat, 24)
    url = f"/api/v1/tiles/{result['dataset_ids'][0]}/{tile.z}/{tile.x}/{tile.y}.png"

    def pixels(**query):
        png = client.get(url, params={"bands": 1, **query})
        assert png.status_code == 200, png.text
        return np.asarray(Image.open(BytesIO(png.content)).convert("RGBA"))

    hidden = pixels()
    assert not (hidden == palette[0]).all(axis=2).any()
    assert all((hidden == color).all(axis=2).any() for color in palette[1:])
    style = dataset["style"] | {"semantic_background_visible": True}
    response = client.put(f"/api/v1/datasets/{result['dataset_ids'][0]}",
                          json={"name": dataset["name"], "style": style})
    assert response.status_code == 200, response.text
    visible = pixels()
    background = (visible == palette[0]).all(axis=2)
    assert background.any() and (hidden[background, 3] == 0).all()
    np.testing.assert_array_equal(visible[~background], hidden[~background])
    assert (visible[:, :, 3] == 0).any()  # NoData stays transparent with background shown.
    np.testing.assert_array_equal(pixels(semantic_background_visible="false"), hidden)
    print(f"Plot results: {first}, {second}; class raster {expected.shape}; SHA256 {model.sha256}")


def test_agent_tries_whole_raster_without_saved_plots_or_default(client, rgb, registered_model):
    obs_id, dataset_id, _path = rgb
    workspace = client.app.state.workspace
    binding = workspace.binding()
    ctx = RunContext(
        deps=AgentDependencies(
            workspace=workspace,
            run_id="project-semantic-agent",
            observation_id=obs_id,
            check_binding=lambda: workspace.assert_binding(binding),
            jobs=client.app.state.jobs,
            plots=Plots(workspace),
        ),
        model=TestModel(),
        usage=RunUsage(),
        tool_name="try_cv_model",
        tool_call_id="try-semantic",
    )
    toolset = cv_bridge_tools(workspace.settings)
    request = LegacyModelRequest(
        observation_id=obs_id,
        dataset_id=dataset_id,
        algorithm="semantic_coverage",
        device="cpu",
        model_id=registered_model.id,
        whole_raster=True,
    )

    async def invoke():
        tool = (await toolset.get_tools(ctx))["try_cv_model"]
        return await toolset.call_tool("try_cv_model", {"request": request}, ctx, tool)

    accepted = asyncio.run(invoke())
    assert accepted.owner_run_id == "project-semantic-agent"
    job = wait_job(client, accepted.id)
    assert job["state"] == "succeeded", job
    assert asyncio.run(invoke()).id == accepted.id
    assert not job["result"]["dataset_ids"]
    rows = client.get(COVERAGE, params={"job_id": job["id"]}).json()
    assert len(rows) == 5
    assert all(
        row["sampling_scope"] == "raster" and "stale_geometry" not in row["qc"] for row in rows
    )
    assert next(row for row in rows if row["trait"] == "semantic_coverage:1")[
        "value"
    ] == pytest.approx(100 * 16 / 268)
    assert client.get(DEFAULTS).json()["defaults"] == {}


def test_cancel_pending_semantic_job_leaves_no_results(client, rgb, registered_model):
    obs_id, dataset_id, _path = rgb
    jobs = client.app.state.jobs
    for _ in range(jobs.cpu_slots):
        assert jobs.slots.acquire(timeout=1)
    try:
        response = client.post(
            RUN,
            json={
                "observation_id": obs_id,
                "dataset_id": dataset_id,
                "algorithm": "semantic_coverage",
                "device": "cpu",
                "model_id": registered_model.id,
                "whole_raster": True,
                "class_raster": True,
            },
        )
        assert response.status_code == 200, response.text
        job_id = response.json()["id"]
        assert client.post(f"/api/v1/jobs/{job_id}:cancel").status_code == 200
        job = wait_job(client, job_id)
        assert job["state"] == "cancelled"
        workspace = client.app.state.workspace
        assert not workspace.list("trait_measurement")
        assert not (workspace.require() / "rasters" / f"semantic-{job_id}.tif").exists()
    finally:
        for _ in range(jobs.cpu_slots):
            jobs.slots.release()


def test_overlap_uses_weighted_logits_and_geographic_gsd(registered_model):
    from types import SimpleNamespace

    from rasterio.crs import CRS
    from rasterio.windows import Window

    src = SimpleNamespace(
        crs=CRS.from_epsg(4326),
        width=28,
        height=16,
        transform=from_origin(116, 30, 0.000001, 0.000001),
    )
    grid = _gsd(src, registered_model.model_dump())
    assert grid["source_gsd_cm"] == pytest.approx([9.65, 11.09], abs=0.03)
    assert grid["metric_pixel_area_m2"] is None
    projected = SimpleNamespace(
        crs=CRS.from_string("+proj=utm +zone=50 +datum=WGS84 +units=km +no_defs"),
        width=28,
        height=16,
        transform=from_origin(500, 3300, 0.00001, 0.00001),
    )
    metric = _gsd(projected, registered_model.model_dump())
    assert metric["source_gsd_cm"] == pytest.approx([1, 1])
    assert metric["metric_pixel_area_m2"] == pytest.approx(0.0001)
    grid.update(inference_size=[28, 16], source_pixels_per_inference_pixel=[1, 1])
    inference = _Inference(src, [1, 2, 3], registered_model, grid, 0.25)
    valid = np.ones((16, 16), dtype=bool)
    first = np.broadcast_to(np.array([1, 0, 0], dtype=np.float32)[:, None, None], (3, 16, 16))
    second = np.broadcast_to(np.array([0, 10, 0], dtype=np.float32)[:, None, None], (3, 16, 16))
    inference.tile = lambda x, _y: (first if x == 0 else second, valid)
    predicted = inference.classes(Window(0, 0, 28, 16), np.ones((16, 28), dtype=bool))
    assert (predicted[:, :12] == 0).all()
    assert (
        predicted[:, 12:] == 1
    ).all()  # The low-weight, high-logit neighbour wins on the first overlap pixel.
