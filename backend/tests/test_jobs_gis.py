import numpy as np
import pytest
import rasterio
from conftest import wait_job
from rasterio.transform import from_origin
from test_plots import save_payload


@pytest.fixture
def raster(tmp_path):
    path = tmp_path / "测试 影像 #100%.tif"
    values = np.arange(1024 * 1024, dtype=np.uint16).reshape(1024, 1024)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=1024,
        height=1024,
        count=3,
        dtype="uint16",
        crs="EPSG:32650",
        transform=from_origin(500000, 3300000, 0.05, 0.05),
    ) as dst:
        for band in range(1, 4):
            dst.write(values, band)
    return path


def test_real_cog_pipeline(client, observation, raster):
    client.app.state.access.grant(str(raster))
    result = client.post(
        "/api/v1/datasets:import",
        json={
            "path": str(raster),
            "observation_id": observation["observation"]["id"],
            "kind": "raster",
        },
    )
    assert result.status_code == 200, result.text
    job = wait_job(client, result.json()["id"])
    assert job["state"] == "succeeded", job
    dataset = client.get("/api/v1/datasets").json()[0]
    root = client.app.state.workspace.require()
    with rasterio.open(root / dataset["data"]["path_rel"]) as src:
        assert src.crs.to_epsg() == 32650
        assert src.tags(ns="IMAGE_STRUCTURE")["LAYOUT"] == "COG"
        assert src.overviews(1)
    assert (
        client.get(f"/api/v1/datasets/{dataset['id']}/thumbnail").headers["content-type"]
        == "image/png"
    )
    from morecantile import tms

    bbox = dataset["data"]["bbox"]
    tile = tms.get("WebMercatorQuad").tile((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2, 18)
    response = client.get(f"/api/v1/tiles/{dataset['id']}/{tile.z}/{tile.x}/{tile.y}.png")
    assert response.status_code == 200, response.text[:100]
    assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert (
        client.get(
            f"/api/v1/tiles/{dataset['id']}/{tile.z}/{tile.x}/{tile.y}.png?bands=99"
        ).status_code
        == 400
    )


def test_cancel_queued_job(client, observation, raster):
    runner = client.app.state.jobs
    runner.slots.acquire()
    runner.slots.acquire()
    try:
        client.app.state.access.grant(str(raster))
        identifier = client.post(
            "/api/v1/datasets:import",
            json={
                "path": str(raster),
                "observation_id": observation["observation"]["id"],
                "kind": "raster",
            },
        ).json()["id"]
        assert client.post("/api/v1/workspace/close").status_code == 409
        client.post(f"/api/v1/jobs/{identifier}:cancel")
        assert wait_job(client, identifier)["state"] == "cancelled"
        assert not client.get("/api/v1/datasets").json()
    finally:
        runner.slots.release()
        runner.slots.release()


def test_failed_job_does_not_register_dataset(client, observation, tmp_path):
    path = tmp_path / "损坏文件.tif"
    path.write_bytes(b"invalid")
    client.app.state.access.grant(str(path))
    identifier = client.post(
        "/api/v1/datasets:import",
        json={
            "path": str(path),
            "observation_id": observation["observation"]["id"],
            "kind": "raster",
        },
    ).json()["id"]
    assert wait_job(client, identifier)["state"] == "failed"
    assert not client.get("/api/v1/datasets").json()
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize(
    "driver,extension", [("GeoJSON", ".geojson"), ("GPKG", ".gpkg"), ("ESRI Shapefile", ".shp")]
)
def test_vector_exchange(client, observation, tmp_path, driver, extension):
    payload = save_payload(client, observation)
    assert client.post("/api/v1/plots:batch", json=payload).status_code == 200
    path = tmp_path / ("中文 小区 #100%" + extension)
    client.app.state.access.grant(str(path))
    response = client.post(
        "/api/v1/plots:export",
        json={"path": str(path), "observation_id": payload["observation_id"], "format": driver},
    )
    job = wait_job(client, response.json()["id"])
    assert job["state"] == "succeeded", job
    response = client.post(
        "/api/v1/plots:import",
        json={"path": str(path), "observation_id": payload["observation_id"]},
    )
    imported = wait_job(client, response.json()["id"])
    assert imported["state"] == "succeeded", imported
    assert len(imported["result"]["pending"]["features"]) == 6
    assert path.exists()


def test_sse_event_replay(client):
    events = client.app.state.events
    for count in range(4):
        events.emit("job.updated", {"id": str(count)})
    replayed = [item for item in events.after(0) if item["event"] == "job.updated"]
    assert [item["data"]["id"] for item in replayed] == ["0", "1", "2", "3"]
    cursor = replayed[1]["id"]
    assert [item["id"] for item in events.after(cursor)] == [item["id"] for item in replayed[2:]]


def test_running_job_cancellation_cleans_stage(client, observation, raster):
    import time

    client.app.state.access.grant(str(raster))
    identifier = client.post(
        "/api/v1/datasets:import",
        json={
            "path": str(raster),
            "observation_id": observation["observation"]["id"],
            "kind": "raster",
        },
    ).json()["id"]
    runner = client.app.state.jobs
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        control = runner.active.get(identifier)
        if control and control["process"] and control["process"].pid:
            break
        time.sleep(0.01)
    client.post(f"/api/v1/jobs/{identifier}:cancel")
    assert wait_job(client, identifier)["state"] == "cancelled"
    assert not (client.app.state.workspace.require() / "cache" / identifier).exists()


def test_xlsx_import_preview(client, observation, tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "中文 数据.xlsx"
    book = Workbook()
    book.active.append(["plot_code", "trait"])
    book.active.append(["320682RGT01F01P001", 3.5])
    book.save(path)
    client.app.state.access.grant(str(path))
    response = client.post(
        "/api/v1/datasets:import",
        json={
            "path": str(path),
            "observation_id": observation["observation"]["id"],
            "kind": "table",
        },
    )
    job = wait_job(client, response.json()["id"])
    assert job["state"] == "succeeded", job
    dataset = client.get("/api/v1/datasets").json()[0]
    rows = client.get(f"/api/v1/datasets/{dataset['id']}/rows").json()
    assert rows == {"rows": [{"plot_code": "320682RGT01F01P001", "trait": "3.5"}], "total": 1}
