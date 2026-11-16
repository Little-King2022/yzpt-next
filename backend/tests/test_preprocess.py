import json
import shutil
from pathlib import Path

import numpy as np
import pytest
import rasterio
from conftest import wait_job
from rasterio.transform import from_origin
from shapely.geometry import Polygon, mapping

from app.core import UserError
from app.preprocess.kernel import raster_tool


@pytest.fixture
def source(client, observation, tmp_path):
    path = tmp_path / "中文 多波段 影像.tif"
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=1024,
        height=1024,
        count=3,
        dtype="uint16",
        nodata=0,
        crs="EPSG:32650",
        transform=from_origin(500000, 3300000, 1, 1),
    ) as dst:
        for index in range(1, 4):
            data = np.full((1024, 1024), index * 1000, dtype="uint16")
            data[:8] = 0
            dst.write(data, index)
            dst.set_band_description(index, f"Band {index}")
    client.app.state.access.grant(str(path))
    job = client.post(
        "/api/v1/datasets:import",
        json={"path": str(path), "observation_id": observation["observation"]["id"]},
    ).json()
    assert wait_job(client, job["id"])["state"] == "succeeded"
    return client.get("/api/v1/datasets").json()[0]


def submit(client, observation, source, tool, **kwargs):
    response = client.post(
        "/api/v1/jobs",
        json={
            "type": "preprocess",
            "params": {
                "tool": tool,
                "observation_id": observation["observation"]["id"],
                "inputs": [{"dataset_id": source["id"]}],
                **kwargs,
            },
        },
    )
    assert response.status_code == 200, response.text
    return wait_job(client, response.json()["id"])


@pytest.mark.parametrize(
    "tool,params,epsg,size",
    [
        ("resample", {"resolution": 2}, 32650, 512),
        ("reproject", {"crs": "EPSG:3857"}, 3857, None),
        (
            "standardize",
            {
                "crs": "EPSG:32650",
                "resolution": 2,
                "dtype": "float32",
                "nodata": -9999,
                "name_template": "{observation}_{date}_{sensor}_{name}",
            },
            32650,
            512,
        ),
        (
            "clip",
            {"bbox": [500100, 3299500, 500500, 3299900], "bbox_crs": "EPSG:32650"},
            32650,
            400,
        ),
    ],
)
def test_transform_tools(client, observation, source, tool, params, epsg, size):
    job = submit(client, observation, source, tool, **params)
    assert job["state"] == "succeeded", job
    dataset = job["result"]["datasets"][0]
    with rasterio.open(client.app.state.workspace.require() / dataset["path_rel"]) as src:
        assert src.crs.to_epsg() == epsg
        assert src.count == 3
        assert src.is_tiled
        assert src.tags(ns="IMAGE_STRUCTURE")["LAYOUT"] == "COG"
        if size:
            assert src.width == src.height == size
            assert src.read(2, window=((100, 101), (100, 101)))[0, 0] == 2000
        if tool == "standardize":
            assert src.dtypes[0] == "float32"
            assert src.nodata == -9999
    assert dataset["role"] == "derived"
    assert dataset["meta"]["statistics"]
    assert dataset["meta"]["provenance"]["inputs"] == [source["id"]]


def test_stack_and_mosaic(client, observation, source):
    inputs = [
        {"dataset_id": source["id"], "bands": [3, 1]},
        {"dataset_id": source["id"], "bands": [2]},
    ]
    job = submit(client, observation, source, "stack", inputs=inputs)
    assert job["state"] == "succeeded", job
    with rasterio.open(
        client.app.state.workspace.require() / job["result"]["datasets"][0]["path_rel"]
    ) as src:
        assert src.descriptions == ("Band 3", "Band 1", "Band 2")
        assert list(src.read(window=((100, 101), (100, 101)))[:, 0, 0]) == [3000, 1000, 2000]
        assert src.overviews(1)
    other = submit(client, observation, source, "reproject", crs="EPSG:3857")["result"]["datasets"][
        0
    ]
    for method in ("first", "last", "min", "max"):
        job = submit(
            client,
            observation,
            source,
            "mosaic",
            inputs=[{"dataset_id": source["id"]}, {"dataset_id": other["id"]}],
            overlap=method,
        )
        assert job["state"] == "succeeded", job
        with rasterio.open(
            client.app.state.workspace.require() / job["result"]["datasets"][0]["path_rel"]
        ) as src:
            assert src.crs.to_epsg() == 32650
            assert src.read(1, window=((100, 101), (100, 101)))[0, 0] == 1000


def test_plot_split_replace_and_masks(client, observation, source, monkeypatch):
    from pyproj import Transformer
    from shapely.ops import transform

    geom = Polygon([(500100, 3299900), (500500, 3299900), (500100, 3299500)])
    geom = transform(Transformer.from_crs(32650, 4326, always_xy=True).transform, geom)
    response = client.post(
        "/api/v1/plots:batch",
        json={
            "observation_id": observation["observation"]["id"],
            "field_id": observation["field"]["id"],
            "crs": "EPSG:4326",
            "revision": 0,
            "features": [{"geometry": mapping(geom)}],
        },
    )
    assert response.status_code == 200, response.text
    for buffer in (0, -5):
        job = submit(client, observation, source, "plot_split", buffer_m=buffer)
        assert job["state"] == "succeeded", job
        dataset = client.get(
            "/api/v1/plot-crops", params={"observation_id": observation["observation"]["id"]}
        ).json()[0]
        root = client.app.state.workspace.require()
        items = dataset["meta"]["items"]
        assert (
            json.loads((root / dataset["path_rel"] / "index.json").read_text(encoding="utf-8"))
            == items
        )
        assert len(list((root / dataset["path_rel"]).glob("*.tif"))) == 1
        assert dataset["meta"]["count"] == 1
        assert dataset["size_bytes"] == sum(
            path.stat().st_size for path in (root / dataset["path_rel"]).iterdir()
        )
        # A replaced record keeps its id, and the thumbnail follows it.
        assert dataset["thumbnail_rel"] == f"thumbnails/{dataset['id']}.png"
        assert (root / dataset["thumbnail_rel"]).is_file()
        assert (
            client.get(f"/api/v1/datasets/{dataset['id']}/thumbnail").headers["content-type"]
            == "image/png"
        )
        with rasterio.open(root / items[0]["path_rel"]) as src:
            assert src.is_tiled
            sample = src.read(1, window=((0, min(400, src.height)), (0, min(400, src.width))))
            assert (sample == 0).any() and (sample == 1000).any()
    assert (
        len(
            client.get(
                "/api/v1/plot-crops", params={"observation_id": observation["observation"]["id"]}
            ).json()
        )
        == 1
    )
    assert client.get("/api/v1/observation-stats").json()[0]["plot_crops"] == 1

    # Records created before size tracking are backfilled when the catalogue is read.
    ws = client.app.state.workspace
    root = ws.require()
    ws.update("dataset", dataset["id"], {"size_bytes": 0, "meta": dataset["meta"] | {"count": 0}})
    crop = next(
        item
        for item in client.get("/api/v1/datasets").json()
        if item["data"]["kind"] == "plot_crop"
    )
    assert crop["data"]["size_bytes"] > 0 and crop["data"]["meta"]["count"] == 1

    commands = []
    monkeypatch.setattr(
        "subprocess.Popen", lambda command, *args, **kwargs: commands.append(command)
    )
    assert client.post(f"/api/v1/datasets/{dataset['id']}:reveal").status_code == 204
    assert [Path(part) for part in commands[0][1:]] == [(root / dataset["path_rel"]).resolve()]
    shutil.rmtree(root / dataset["path_rel"])
    assert client.post(f"/api/v1/datasets/{dataset['id']}:reveal").status_code == 404
    assert len(commands) == 1


def test_partial_failure_and_cancel(client, observation, source):
    ws = client.app.state.workspace
    bad = ws.add(
        "dataset",
        {"kind": "raster", "name": "missing", "path_rel": "rasters/missing.tif"},
        observation["observation"]["id"],
    )
    inputs = [{"dataset_id": bad["id"]}, {"dataset_id": source["id"]}]
    job = submit(client, observation, source, "resample", inputs=inputs, resolution=2)
    assert job["state"] == "succeeded", job
    assert [item["state"] for item in job["result"]["items"]] == ["failed", "succeeded"]
    failed = submit(client, observation, source, "resample", inputs=inputs[:1], resolution=2)
    assert failed["state"] == "failed" and failed["result"]["items"][0]["message"]
    runner = client.app.state.jobs
    runner.slots.acquire()
    runner.slots.acquire()
    before = len(ws.list("dataset"))
    try:
        response = client.post(
            "/api/v1/jobs",
            json={
                "type": "preprocess",
                "params": {
                    "tool": "resample",
                    "observation_id": observation["observation"]["id"],
                    "inputs": inputs[1:],
                    "resolution": 2,
                },
            },
        ).json()
        runner.cancel(response["id"])
        assert wait_job(client, response["id"])["state"] == "cancelled"
    finally:
        runner.slots.release()
        runner.slots.release()
    assert len(ws.list("dataset")) == before
    assert not (ws.require() / "cache" / response["id"]).exists()


@pytest.mark.parametrize(
    "format,extension",
    [
        ("GeoTIFF", "tif"),
        ("COG", "tif"),
        ("ERDAS IMG", "img"),
        ("ENVI", "dat"),
        ("PNG", "png"),
        ("JPEG", "jpg"),
    ],
)
def test_convert(client, observation, source, tmp_path, format, extension):
    output = tmp_path / "中文 输出"
    output.mkdir()
    client.app.state.access.grant(str(output))
    job = submit(
        client,
        observation,
        source,
        "convert",
        format=format,
        output_directory=str(output),
        add_to_observation=True,
    )
    assert job["state"] == "succeeded", job
    file = next(output.glob(f"*.{extension}"))
    with rasterio.open(file) as src:
        assert src.count == 3
        assert src.dtypes[0] == ("uint8" if format in ("PNG", "JPEG") else "uint16")


def test_api_validation_crs_and_drafts(client, observation):
    response = client.post(
        "/api/v1/jobs", json={"type": "preprocess", "params": {"tool": "geometric"}}
    )
    assert response.status_code == 422
    assert client.get("/api/v1/crs", params={"q": "4326"}).json()[0]["code"] == "EPSG:4326"
    assert (
        sum(
            option["recommended"]
            for option in client.get("/api/v1/crs", params={"near": "117,30"}).json()
        )
        == 2
    )
    path = f"/api/v1/tool-drafts/{observation['observation']['id']}/geometric"
    assert client.put(path, json={"state": {"points": []}}).status_code == 200
    assert client.get(path).json() == {"state": {"points": []}}
    assert client.get(f"/api/v1/drafts/{observation['observation']['id']}").json() is None


def test_multiple_outputs_visibility_and_cancel_running(client, observation, source):
    import time

    ws = client.app.state.workspace
    job = submit(
        client,
        observation,
        source,
        "resample",
        resolution=2,
        inputs=[{"dataset_id": source["id"]}, {"dataset_id": source["id"]}],
    )
    assert job["state"] == "succeeded", job
    assert len(job["result"]["dataset_ids"]) == 2
    assert [dataset["style"]["visible"] for dataset in job["result"]["datasets"]] == [True, False]
    before = {item["id"] for item in ws.list("dataset")}
    files = {str(file) for file in (ws.require() / "rasters").iterdir()}
    response = client.post(
        "/api/v1/jobs",
        json={
            "type": "preprocess",
            "params": {
                "tool": "resample",
                "resolution": 0.25,
                "observation_id": observation["observation"]["id"],
                "inputs": [{"dataset_id": source["id"]}],
            },
        },
    )
    assert response.status_code == 200, response.text
    identifier = response.json()["id"]
    stage = ws.require() / "cache" / identifier
    deadline = time.monotonic() + 15
    while not (stage / "work-0.tif").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert stage.exists(), "Worker never entered preprocessing"
    client.post(f"/api/v1/jobs/{identifier}:cancel")
    assert wait_job(client, identifier)["state"] == "cancelled"
    assert {item["id"] for item in ws.list("dataset")} == before
    assert {str(file) for file in (ws.require() / "rasters").iterdir()} == files
    assert not stage.exists()


def test_external_collision_rolls_back_dataset_and_files(client, observation, source, tmp_path):
    directory = tmp_path / "已有 输出"
    directory.mkdir()
    existing = directory / "existing.tif"
    existing.write_bytes(b"original")
    client.app.state.access.grant(str(directory))
    ws = client.app.state.workspace
    datasets = ws.list("dataset")
    rasters = list((ws.require() / "rasters").glob("*"))
    job = submit(
        client,
        observation,
        source,
        "convert",
        format="COG",
        output_directory=str(directory),
        name="existing",
        add_to_observation=True,
    )
    assert job["state"] == "failed"
    assert job["result"]["items"][0]["error_code"] == "output_exists"
    assert existing.read_bytes() == b"original"
    assert ws.list("dataset") == datasets
    assert list((ws.require() / "rasters").glob("*")) == rasters
    assert not (ws.require() / "cache" / job["id"]).exists()


@pytest.mark.parametrize(
    "tool,extra",
    [
        ("resample", {"resolution": -1}),
        ("reproject", {"crs": "invalid"}),
        ("standardize", {"crs": "EPSG:4326", "resolution": 1, "dtype": "uint8", "nodata": -1}),
        ("standardize", {"crs": "EPSG:4326", "resolution": 1, "name_template": "{name.__class__}"}),
    ],
)
def test_parameter_boundaries(client, observation, tool, extra):
    response = client.post(
        "/api/v1/jobs",
        json={
            "type": "preprocess",
            "params": {
                "tool": tool,
                "inputs": [{"dataset_id": "not-accessed"}],
                "observation_id": observation["observation"]["id"],
                **extra,
            },
        },
    )
    assert response.status_code == 422


def test_convert_collision_is_one_failed_item(client, observation, source, tmp_path):
    import shutil

    ws = client.app.state.workspace
    output = tmp_path / "批量 输出"
    output.mkdir()
    existing = output / (source["name"] + ".tif")
    existing.write_bytes(b"original")
    external = tmp_path / "另一个 输入.tif"
    shutil.copyfile(ws.require() / source["data"]["path_rel"], external)
    client.app.state.access.grant(str(output))
    client.app.state.access.grant(str(external))
    job = submit(
        client,
        observation,
        source,
        "convert",
        format="COG",
        output_directory=str(output),
        inputs=[{"dataset_id": source["id"]}, {"path": str(external)}],
    )
    assert job["state"] == "succeeded", job
    assert [item["state"] for item in job["result"]["items"]] == ["failed", "succeeded"]
    assert existing.read_bytes() == b"original"
    assert (output / external.name).is_file()


def test_cancel_during_external_publication_rolls_back(client, observation, tmp_path, monkeypatch):
    import threading
    from pathlib import Path

    from app.core import UserError

    ws = client.app.state.workspace
    stage = ws.require() / "cache" / "publish-cancel"
    stage.mkdir()
    source = stage / "output.tif"
    source.write_bytes(b"bounded test data")
    target = tmp_path / "cancelled.tif"
    binding = ws.binding()
    data = {
        "id": "publish-cancel",
        "type": "preprocess",
        "state": "running",
        "params": {"observation_id": observation["observation"]["id"]},
        "publication_state": "accepted",
        "workspace_id": binding["workspace_id"],
        "workspace_epoch": binding["workspace_epoch"],
    }
    ws.add("job", data, identifier=data["id"])
    control = {"root": ws.require(), "binding": binding, "cancel": threading.Event()}
    original_open = Path.open

    def intercept(path, mode="r", *args, **kwargs):
        if path == source and mode == "rb":
            control["cancel"].set()
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", intercept)
    with pytest.raises(UserError, match="已取消"):
        client.app.state.jobs._publish(
            "publish-cancel",
            control,
            data,
            {"exports": {str(source.relative_to(ws.require())): str(target)}},
        )
    assert not target.exists()
    assert not ws.list("dataset")
    assert not ws.list("artifact")
    journal = ws.require() / "results/job-publication/publish-cancel/publication.json"
    assert json.loads(journal.read_text("utf-8"))["phase"] == "rolled_back"
    assert ws.get("job", data["id"])["data"]["publication_state"] == "accepted"


@pytest.mark.parametrize("tool", ["reproject", "standardize", "mosaic"])
def test_resolution_guard_before_output_creation(tmp_path, tool):
    path = tmp_path / "中文 分辨率.tif"
    geographic = tool != "mosaic"
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=32,
        height=32,
        count=1,
        dtype="uint16",
        crs="EPSG:4326" if geographic else "EPSG:32650",
        transform=from_origin(117, 30, 5e-7, 5e-7)
        if geographic
        else from_origin(500000, 3300000, 1, 1),
    ) as dst:
        dst.write(np.full((1, 32, 32), 42, dtype="uint16"))
    output = tmp_path / "never-created.tif"
    params = {
        "tool": tool,
        "crs": "EPSG:32650",
        "resolution": 5e-7,
        "resolution_mode": "custom",
        "inputs": [{}],
    }
    with pytest.raises(UserError) as error:
        raster_tool([path], output, params, lambda *_: None)
    assert error.value.code == "resolution_too_fine"
    assert error.value.title == "目标分辨率过细"
    assert not output.exists()


@pytest.mark.parametrize("tool", ["reproject", "mosaic", "stack"])
def test_pixel_count_guard_before_allocation(tmp_path, tool):
    path = tmp_path / "large-metadata.vrt"
    path.write_text(
        """<VRTDataset rasterXSize="65537" rasterYSize="65537">
      <SRS>EPSG:32650</SRS><GeoTransform>500000,1,0,3300000,0,-1</GeoTransform>
      <VRTRasterBand dataType="UInt16" band="1"/>
    </VRTDataset>""",
        encoding="utf-8",
    )
    output = tmp_path / "never-created.tif"
    with pytest.raises(UserError) as error:
        raster_tool(
            [path], output, {"tool": tool, "crs": "EPSG:32650", "inputs": [{}]}, lambda *_: None
        )
    assert error.value.code == "output_too_large"
    assert error.value.title == "输出影像过大"
    assert not output.exists()


def test_target_crs_native_resolution_endpoint(client, source):
    for crs, unit, geographic in [("EPSG:32650", "metre", False), ("EPSG:4269", "degree", True)]:
        response = client.get(
            "/api/v1/crs/resolution", params={"dataset_id": source["id"], "crs": crs}
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["unit"] == unit and result["geographic"] is geographic
        assert result["resolution"] > 0
        assert (result["resolution"] < 0.0001) if geographic else result["resolution"] == 1
