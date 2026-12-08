import hashlib
import os
import time
from pathlib import Path

import numpy as np
import pytest
import rasterio
from affine import Affine
from conftest import wait_job
from rasterio.transform import from_origin


def imported(client, observation_id, path):
    client.app.state.access.grant(str(path))
    resp = client.post(
        "/api/v1/datasets:import", json={"path": str(path), "observation_id": observation_id}
    )
    assert resp.is_success, resp.text
    result = wait_job(client, resp.json()["id"])
    assert result["state"] == "succeeded", result
    return result["result"]["dataset_id"]


def another_observation(client, experiment_id, sensor_id):
    response = client.post(
        "/api/v1/observations",
        json={
            "experiment_id": experiment_id,
            "sensor_profile_id": sensor_id,
            "code": "R02",
            "name": "参考航次",
            "observed_at": "2026-11-12T00:00:00Z",
        },
    )
    assert response.is_success, response.text
    return response.json()["id"]


def test_automatic_registration_publishes_aligned_cog_in_source_observation(
    client, observation, tmp_path
):
    source_observation = observation["observation"]["id"]
    reference_observation = another_observation(
        client, observation["experiment"]["id"], observation["sensor"]["id"]
    )
    ref = np.random.default_rng(41).integers(1, 65535, (480, 480), dtype="uint16")
    moving = np.zeros_like(ref)
    moving[9:, 17:] = ref[:-9, :-17]
    grid = from_origin(500000, 3300000, 1, 1)
    ids = []
    for name, values, obs in (
        ("移动影像", moving, source_observation),
        ("参考影像", ref, reference_observation),
    ):
        path = tmp_path / f"{name}.tif"
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            count=1,
            height=480,
            width=480,
            dtype="uint16",
            nodata=0,
            transform=grid,
            crs="EPSG:32650",
        ) as out:
            out.write(values, 1)
        ids.append(imported(client, obs, path))
    request = {
        "type": "preprocess",
        "params": {
            "tool": "registration",
            "method": "automatic",
            "observation_id": source_observation,
            "inputs": [{"dataset_id": identifier} for identifier in ids],
        },
    }
    header = {"Idempotency-Key": "automatic-registration"}
    submit = client.post("/api/v1/jobs", json=request, headers=header)
    assert submit.is_success, submit.text
    job = wait_job(client, submit.json()["id"])
    assert job["state"] == "succeeded", job
    assert client.post("/api/v1/jobs", json=request, headers=header).json()["id"] == job["id"]
    record = client.app.state.workspace.get("dataset", job["result"]["dataset_id"])
    assert record["parent_id"] == source_observation
    provenance = record["data"]["meta"]["provenance"]
    assert provenance["inputs"] == ids
    diagnostics = provenance["diagnostics"]
    assert diagnostics["method"] == "automatic" and diagnostics["matching"]["inliers"] >= 12
    assert diagnostics["point_count"] == len(diagnostics["matching"]["points"])
    assert diagnostics["rmse_pixels"] < 1
    affine = Affine.from_gdal(*diagnostics["pixel_to_target_gdal"])
    assert affine @ (240, 240) == pytest.approx(grid @ (223, 231), abs=0.2)
    assert record["data"]["meta"]["horizontal_unit"] == "metre"
    with rasterio.open(client.app.state.workspace.require() / record["data"]["path_rel"]) as raster:
        assert raster.transform == grid and raster.tags(ns="IMAGE_STRUCTURE")["LAYOUT"] == "COG"
        np.testing.assert_array_equal(raster.read(1)[32:-32, 32:-32], ref[32:-32, 32:-32])

    other = client.post("/api/v1/experiments", json={"code": "OTHER", "name": "其他试验"}).json()
    other_obs = another_observation(client, other["id"], observation["sensor"]["id"])
    request["params"]["inputs"][1]["dataset_id"] = imported(client, other_obs, path)
    assert client.post("/api/v1/jobs", json=request).status_code == 400


def test_calibration_chain_publishes_units_and_refuses_repeated_atmospheric_correction(
    client, observation, tmp_path
):
    obs = observation["observation"]["id"]
    path = tmp_path / "多波段原图.tif"
    values = np.arange(64 * 64, dtype="uint16").reshape((64, 64)) + 100
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=64,
        height=64,
        count=1,
        dtype="uint16",
        transform=from_origin(500000, 3300000, 1, 1),
        crs="EPSG:32650",
    ) as out:
        out.write(values, 1)
    fingerprint = hashlib.sha256(path.read_bytes()).digest()
    identifier = imported(client, obs, path)

    def submit(source_id, **params):
        return client.post(
            "/api/v1/jobs",
            json={
                "type": "preprocess",
                "params": dict(params, observation_id=obs, inputs=[{"dataset_id": source_id}]),
            },
        )

    calibrated = wait_job(
        client,
        submit(
            identifier,
            tool="radiometric",
            method="gain_offset",
            output_quantity="toa_reflectance",
            gains=[0.0002],
            offsets=[0],
        ).json()["id"],
    )
    assert calibrated["state"] == "succeeded", calibrated
    calibrated_id = calibrated["result"]["dataset_id"]
    header = client.get(f"/api/v1/datasets/{calibrated_id}/calibration-header").json()
    assert header["physical_quantity"] == "toa_reflectance" and header["bands"][0]["scale"] == 1
    method = dict(tool="atmospheric", method="dos1", input_quantity="toa_reflectance")
    corrected = wait_job(client, submit(calibrated_id, **method).json()["id"])
    assert corrected["state"] == "succeeded", corrected
    record = corrected["result"]["datasets"][0]
    assert (
        record["meta"]["physical_quantity"] == "surface_reflectance"
        and record["meta"]["unit"] == "1"
    )
    with rasterio.open(client.app.state.workspace.require() / record["path_rel"]) as out:
        assert out.tags(ns="IMAGE_STRUCTURE")["LAYOUT"] == "COG"
        np.testing.assert_allclose(out.read(1), values * 0.0002 - 0.01, atol=1e-7)
    assert submit(record["id"], **method).status_code == 400
    assert hashlib.sha256(path.read_bytes()).digest() == fingerprint

    workspace = client.app.state.workspace
    data = workspace.get("dataset", identifier)["data"]
    workspace.update("dataset", identifier, data | {"meta": data["meta"] | {"data_role": "dsm"}})
    unsupported = client.get(f"/api/v1/datasets/{identifier}/calibration-header").json()
    assert unsupported["supported_inputs"] == []
    assert submit(identifier, **method).status_code == 400
    assert (
        submit(
            identifier,
            tool="radiometric",
            method="gain_offset",
            gains=[0.0001],
            offsets=[0],
            output_quantity="toa_reflectance",
        ).status_code
        == 400
    )


def test_automatic_refuses_untextured_pair(tmp_path):
    from app.core import UserError
    from app.preprocess.registration_matching import match_points

    path = tmp_path / "均匀影像.tif"
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=96,
        height=96,
        count=1,
        dtype="uint8",
        transform=from_origin(500000, 3300000, 1, 1),
        crs="EPSG:32650",
    ) as out:
        out.write(np.ones((96, 96), dtype="uint8"), 1)
    with pytest.raises(UserError, match="纹理"):
        match_points([path, path], lambda *_: None)


def test_class_mask_keeps_legend_and_rejects_interpolation(client, observation, tmp_path):
    obs = observation["observation"]["id"]
    path = tmp_path / "分类.tif"
    pixels = np.random.default_rng(19).integers(0, 3, (32, 32), dtype="uint8")
    grid = from_origin(500000, 3300000, 1, 1)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=32,
        height=32,
        count=1,
        dtype="uint8",
        transform=grid,
        crs="EPSG:32650",
    ) as dst:
        dst.write(pixels, 1)
    identifier = imported(client, obs, path)
    ws = client.app.state.workspace
    data = ws.get("dataset", identifier)["data"]
    labels = {
        "data_role": "semantic_class_mask",
        "classes": ["背景", "叶", "穗"],
        "class_colors": ["#000000", "#00ff00", "#ffff00"],
    }
    ws.update("dataset", identifier, data | {"meta": data["meta"] | labels})
    points = []
    for i, pixel in enumerate([(0, 0), (32, 0), (0, 32)]):
        x, y = grid @ pixel
        points.append(dict(id=str(i), src_x=x, src_y=y, dst_x=x, dst_y=y))
    params = dict(
        tool="geometric",
        crs="EPSG:32650",
        inputs=[{"dataset_id": identifier}],
        observation_id=obs,
        points=points,
        resampling="bilinear",
    )
    assert (
        client.post("/api/v1/jobs", json={"type": "preprocess", "params": params}).status_code
        == 400
    )
    params["resampling"] = "nearest"
    job = client.post("/api/v1/jobs", json={"type": "preprocess", "params": params}).json()
    output = wait_job(client, job["id"])["result"]["datasets"][0]
    assert {key: output["meta"][key] for key in labels} == labels
    with rasterio.open(ws.require() / output["path_rel"]) as result:
        np.testing.assert_array_equal(result.read(1), pixels)


@pytest.mark.skipif(
    not os.getenv("YZPT_CORRECTION_LIVE_CONFIG"),
    reason="Requires an explicitly selected model profile",
)
def test_live_agent_calibrates_and_corrects_registered_raster(client, observation, tmp_path):
    from app.agent.config import ModelConfiguration
    from app.agent.credentials import key_path
    from app.core import Settings

    source_settings = Settings(Path(os.environ["YZPT_CORRECTION_LIVE_CONFIG"]))
    selected = ModelConfiguration(source_settings).read()
    runtime = client.app.state.agent_runtime
    # Use an isolated workspace and provider snapshot, with no user project files.
    path = tmp_path / "光谱定标样片.tif"
    values = np.arange(96 * 96, dtype="uint16").reshape((96, 96)) + 300
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=96,
        height=96,
        count=1,
        dtype="uint16",
        transform=from_origin(500000, 3300000, 1, 1),
        crs="EPSG:32650",
    ) as dst:
        dst.write(values, 1)
    obs = observation["observation"]["id"]
    source_id = imported(client, obs, path)
    try:
        runtime.config.install_snapshot(selected, source_settings)
        response = client.post(
            "/api/v1/agent/runs",
            json={
                "request_id": "live-correction-acceptance",
                "observation_id": obs,
                "prompt": "请把当前观测中的单波段光谱定标样片从 DN 校正成已含太阳高度修正的大气顶反射率。"
                "标定系数为增益 0.0001、偏移 0。用校正成果继续做 DOS1 大气校正，"
                "暗目标分位数 0.01%，暗目标反射率 0.01。请实际运行两个共享校正作业，"
                "完成后给出两个结果图层。原图保留。",
            },
        )
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        deadline = time.monotonic() + 360
        retries = 0
        while time.monotonic() < deadline:
            run = client.get(f"/api/v1/agent/runs/{run_id}").json()
            if run.get("continuation_run_id"):
                run_id = run["continuation_run_id"]
                continue
            if (
                run["status"] == "failed"
                and run.get("error_code") == "model_service_error"
                and retries < 2
            ):
                retries += 1
                resumed = client.post(
                    f"/api/v1/agent/runs/{run_id}:continue",
                    json={"request_id": f"live-correction-resume-{retries}"},
                )
                assert resumed.status_code == 202, resumed.text
                run_id = resumed.json()["id"]
                continue
            if run["status"] not in {"queued", "running", "waiting_job"}:
                break
            time.sleep(0.4)
        assert run["status"] == "completed", (run["status"], run.get("error_code"))
        jobs = [j for j in runtime.jobs.list() if j["type"] == "preprocess"]
        assert len(jobs) == 2 and all(j["state"] == "succeeded" for j in jobs)
        by_tool = {job["params"]["tool"]: job for job in jobs}
        toa, surface = by_tool["radiometric"], by_tool["atmospheric"]
        assert toa["params"]["inputs"][0]["dataset_id"] == source_id
        assert surface["params"]["inputs"][0]["dataset_id"] == toa["result"]["dataset_id"]
        result = surface["result"]["datasets"][0]
        with rasterio.open(runtime.ws.require() / result["path_rel"]) as out:
            np.testing.assert_allclose(out.read(1), values * 0.0001 - 0.02, atol=1e-7)
    finally:
        if selected.credential_ref:
            key_path(runtime.config.settings, selected.credential_ref).unlink(missing_ok=True)
