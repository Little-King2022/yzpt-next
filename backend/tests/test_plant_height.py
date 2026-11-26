from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box, mapping

from app.core import UserError
from app.phenotyping import run
from app.phenotyping.height import _fit, _fit_ground
from app.phenotyping.schemas import MeasurementRequest
from app.services.phenotyping import list_measurements, prepare_measurement, publish_measurements


def test_curved_ground_rejects_elevated_seeds_and_steep_flights():
    x, y = np.meshgrid(np.linspace(-10, 10, 15), np.linspace(-10, 10, 15))
    ground = 100 + 0.006 * (x ** 2 + y ** 2)
    ground[2::4, 2::4] += 3
    fit = _fit(list(zip(x.ravel(), y.ravel(), ground.ravel(), strict=True)))
    assert 0.5 < fit["inlier_count"] / fit["seed_count"] < 1
    assert fit["rmse_m"] < 0.3
    assert fit["coefficients"][3] > 0 and fit["coefficients"][5] > 0
    with pytest.raises(UserError, match="坡度"):
        _fit(list(zip(x.ravel(), y.ravel(), (x + 100).ravel(), strict=True)))


def raster(ws, oid, name, array, transform, role, unit=None, datum="", **options):
    path = ws.require() / "rasters" / (name + ".tif")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        crs="EPSG:32650",
        transform=transform,
        width=array.shape[1],
        height=array.shape[0],
        count=1,
        dtype="float32",
        nodata=-9999,
    ) as out:
        out.write(array.astype("float32"), 1)
        out.scales = [options.get("scale", 1)]
        out.offsets = [options.get("offset", 0)]
        if mask := options.get("hole"):
            valid = np.full(array.shape, 255, dtype="uint8")
            valid[mask] = 0
            out.write_mask(valid)
    return ws.add(
        "dataset",
        {
            "kind": "raster",
            "name": name,
            "path_rel": path.relative_to(ws.require()).as_posix(),
            "meta": {"data_role": role, "vertical_unit": unit, "vertical_datum": datum},
        },
        oid,
    )


def plot(name, bounds):
    return {
        "id": name,
        "type": "Feature",
        "geometry": mapping(box(*bounds)),
        "properties": {"plot_code": name},
    }


def collection(features):
    return SimpleNamespace(
        collection=lambda _: {"crs": "EPSG:32650", "features": features, "revision": 1}
    )


def test_dtm_alignment_units_signed_p95_missing_and_dependencies(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    ws.update("observation", obs, {"growth_stage": "抽穗期"})
    grid = from_origin(500000, 3300000, 0.1, 0.1)
    dsm = np.full((100, 100), 5.0)
    dsm[:50, :50] += 1.4
    dsm[:25, :50] -= 0.8
    dsm[50:] -= 0.2
    src = raster(ws, obs, "冠层 DSM", dsm, grid, "dsm", "m", "local-test")
    # Coarser ground raster covers only the western 6 m. Scaled values are centimetres.
    dtm = raster(
        ws,
        obs,
        "裸土 DTM",
        np.full((50, 30), 230.0),
        from_origin(500000, 3300000, 0.2, 0.2),
        "dtm",
        "cm",
        "local-test",
        scale=2,
        offset=40,
        hole=(slice(5, 12), slice(5, 12)),
    )
    plots = collection(
        [
            plot("P1", (500000, 3299995, 500005, 3300000)),
            plot("P2", (500000, 3299990, 500005, 3299995)),
            plot("P3", (500007, 3299990, 500010, 3299995)),
        ]
    )
    request = MeasurementRequest(
        observation_id=obs,
        dataset_id=src["id"],
        algorithms=["plant_height"],
        ground_method="dtm",
        dtm_dataset_id=dtm["id"],
    )
    params = prepare_measurement(ws, plots, request)
    result = run(ws.require(), params | {"_job_id": "paired"}, lambda *_: None)
    positive, negative, absent = result["measurements"]
    assert positive["value"] == pytest.approx(1.4, abs=1e-5)
    assert 0.6 < positive["mean"] < 1.4
    assert positive["valid_pixel_count"] < 2500
    assert positive["ground_dataset_id"] == dtm["id"] and positive["growth_stage"] == "抽穗期"
    assert (
        negative["value"] == pytest.approx(-0.2, abs=1e-5)
        and "negative_plot_height" in negative["qc"]
    )
    assert absent["value"] is None and absent["valid_pixel_count"] == 0
    assert result["datasets"][0]["meta"]["bands"][0]["unit"] == "m"
    with ws.session() as session:
        publish_measurements(ws, session, "paired", {}, result)
    ws.update("dataset", dtm["id"], {"meta": dtm["data"]["meta"] | {"vertical_datum": "other"}})
    assert "source_changed" in list_measurements(ws, obs)[0]["qc"]
    with pytest.raises(UserError, match="垂直基准"):
        prepare_measurement(ws, plots, request)


def test_flight_ground_excludes_all_plots_and_keeps_flight_offset(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    step = 0.1
    x0, y0 = 500000, 3300000
    r, c = np.indices((180, 240))
    canopy = 0.01 * c * step + 0.025 * r * step
    shapes = []
    for i, (left, top) in enumerate([(20, 22), (128, 22), (20, 95), (128, 95)]):
        canopy[top : top + 50, left : left + 75] += 0.8 + i
        shapes.append(
            plot(
                str(i),
                (
                    x0 + left * step,
                    y0 - (top + 50) * step,
                    x0 + (left + 75) * step,
                    y0 - top * step,
                ),
            )
        )
    estimates = []
    for offset in (20.0, 130.0):
        dataset = raster(
            ws, obs, f"航次 {offset}", canopy + offset, from_origin(x0, y0, step, step), "dsm", "m"
        )
        request = MeasurementRequest(
            dataset_id=dataset["id"],
            observation_id=obs,
            algorithms=["plant_height"],
            plot_ids=["0"],
        )
        params = prepare_measurement(ws, collection(shapes), request)
        assert len(params["_height"]["layout"]["geometries"]) == 4
        result = run(ws.require(), params | {"_job_id": str(offset)}, lambda *_: None)
        (height,) = result["measurements"]
        assert height["value"] == pytest.approx(0.8, abs=0.01)
        assert height["ground_rmse_m"] < 0.01
        assert result["algorithm_run"]["ground_reference"]["surface"]["inlier_count"] > 7
        estimates.append(height)
    assert estimates[0]["analysis_key"] == estimates[1]["analysis_key"]
    assert estimates[0]["value"] == pytest.approx(estimates[1]["value"], abs=1e-4)


def test_ground_requirements_and_metadata_revision(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    src = raster(
        ws, obs, "无裸土", np.zeros((10, 10)), from_origin(500000, 3300000, 0.1, 0.1), "dsm"
    )
    plots = collection([plot("P", (500000, 3299999, 500001, 3300000))])
    request = MeasurementRequest(
        observation_id=obs, dataset_id=src["id"], algorithms=["plant_height"]
    )
    with pytest.raises(UserError, match="垂直单位"):
        prepare_measurement(ws, plots, request)
    endpoint = f"/api/v1/datasets/{src['id']}/elevation"
    body = {"expected_revision": src["updated_at"], "data_role": "dsm", "vertical_unit": "m"}
    assert client.put(endpoint, json=body).status_code == 200
    assert client.put(endpoint, json=body).status_code == 409
    params = prepare_measurement(ws, plots, request)
    with pytest.raises(UserError, match="地面"):
        run(ws.require(), params | {"_job_id": "no-ground"}, lambda *_: None)


def test_agent_two_stages_publish_to_classic_measurements(client, observation):
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import FunctionModel
    from test_agent_harness import start, tool
    from test_agent_runtime import configure, wait_run

    from app.workflow_models import ReadinessItem

    ws = client.app.state.workspace
    first = observation["observation"]["id"]
    trial = observation["experiment"]["id"]
    ws.update("observation", first, {"growth_stage": "拔节期"})
    second = ws.add(
        "observation",
        {
            "name": "抽穗",
            "observed_at": "2026-11-15",
            "growth_stage": "抽穗期",
            "sensor_profile_id": observation["sensor"]["id"],
        },
        trial,
    )["id"]
    area = {
        "type": "Feature",
        "geometry": mapping(box(500002, 3299992, 500008, 3299998)),
        "properties": {},
    }
    saved = client.post(
        "/api/v1/plots:batch",
        json={
            "observation_id": first,
            "field_id": observation["field"]["id"],
            "type": "FeatureCollection",
            "crs": "EPSG:32650",
            "revision": 0,
            "features": [area],
        },
    )
    assert saved.status_code == 200, saved.text
    copied = client.post(
        "/api/v1/plots:apply",
        json={"source_observation_id": first, "target_observation_id": second},
    )
    assert copied.status_code == 200, copied.text
    transform = from_origin(500000, 3300000, 0.1, 0.1)
    values = np.full((100, 100), 10.0)
    dtm = raster(ws, first, "裸土", values, transform, "dtm", "m", "test")
    items = []
    for oid, height in [(first, 0.6), (second, 1.2)]:
        values[20:80, 20:80] = 10 + height
        dsm = raster(ws, oid, f"DSM {height}", values, transform, "dsm", "m", "test")
        items.append(
            {
                "observation_id": oid,
                "dataset_id": dsm["id"],
                "algorithms": ["plant_height"],
                "ground_method": "dtm",
                "dtm_dataset_id": dtm["id"],
            }
        )
    request = {"experiment_id": trial, "items": items}
    receipts = {}
    step = 0

    async def stream(messages, info):
        nonlocal step
        for message in messages:
            for part in message.parts:
                if isinstance(part, ToolReturnPart):
                    receipts[part.tool_call_id] = part.content
        if "preview" in receipts:
            request["tokens"] = {
                row.observation_id: row.token for row in map(ReadinessItem.model_validate, receipts["preview"])
            }
        jobs = receipts["batch"]["data"]["items"] if "batch" in receipts else []
        calls = [
            ("load_capability", {"id": "phenotyping"}, "load"),
            ("preflight_phenotype_batch", {"request": request}, "preview"),
            ("submit_phenotype_batch", {"request": request}, "batch"),
            ("load_capability", {"id": "domain_compute"}, "load-jobs"),
            ("await_jobs", {"job_ids": [row["job_id"] for row in jobs]}, "wait"),
            ("read_measurements", {"observation_id": second, "trait": "plant_height"}, "height"),
        ]
        if step < len(calls):
            name, arguments, identifier = calls[step]
            step += 1
            yield tool(name, arguments, identifier)
        else:
            yield "两期株高已发布"

    configure(client)
    client.app.state.agent_runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    result = wait_run(client, start(client, observation_id=first)["id"], timeout=90, follow_jobs=True)
    assert result["status"] == "completed", result
    assert receipts["height"].items[0].value == pytest.approx(1.2, abs=1e-5)
    rows = client.get("/api/v1/phenotyping/measurements", params={"experiment_id": trial}).json()
    assert {row["growth_stage"]: round(row["value"], 2) for row in rows} == {
        "拔节期": 0.6,
        "抽穗期": 1.2,
    }
    assert len({row["analysis_key"] for row in rows}) == 1
    assert len({row["plot_code"] for row in rows}) == 1

def test_ground_fit_falls_back_to_bare_cluster_when_canopy_covers_the_alley():
    x, y = np.meshgrid(np.linspace(-12, 12, 17), np.linspace(-12, 12, 17))
    ground = 100 + 0.004 * (x ** 2 + y ** 2)
    cover = (np.arange(x.size).reshape(x.shape) % 2) == 0
    heights = ground.ravel()
    heights[cover.ravel()] += 1.5
    points = list(zip(x.ravel().tolist(), y.ravel().tolist(), heights.tolist(), strict=True))
    with pytest.raises(UserError, match="残差"):
        _fit(points)
    surface, selection = _fit_ground(points)
    assert selection["mode"] == "ground_cluster"
    assert selection["canopy_seed_count"] > 0
    assert selection["cluster_separation_m"] > 0.5
    assert surface["rmse_m"] < 0.3
    assert surface["inlier_count"] > 7
