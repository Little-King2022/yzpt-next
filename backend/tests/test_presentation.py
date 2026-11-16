"""Presentation regressions: semantic previews, completion order and compound CRS."""

import numpy as np
import pytest
import rasterio
from conftest import wait_job
from pyproj import CRS, Transformer
from rasterio.transform import from_origin
from test_agent_importing import (
    test_vector_source_and_plot_save_are_idempotent_and_preserve_drafts as vector_regression,
)

from app.core import UserError
from app.schemas import ImportInput
from app.services.importing import submit_import
from app.services.presentation import arrange_raster_layers


def compound_wkt():
    horizontal = CRS.from_epsg(32650).to_wkt(version="WKT1_GDAL")
    return f'COMPD_CS["WGS 84 / UTM zone 50N + unknown",{horizontal},VERT_CS["unknown",VERT_DATUM["unknown",2005],UNIT["metre",1],AXIS["Gravity-related height",UP]]]'


def test_compound_crs_resolves_horizontal_definition_without_url_path(client):
    wkt = compound_wkt()
    result = client.post("/api/v1/crs:resolve", json={"crs": wkt})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["code"] == wkt
    definition = CRS.from_proj4(body["definition"])
    assert definition.to_epsg() == 32650 and len(definition.axis_info) == 2
    assert Transformer.from_crs(definition, 4326, always_xy=True).transform(500000, 3300000)[0] == pytest.approx(117)
    assert client.post("/api/v1/crs:resolve", json={"crs": "invalid CRS"}).status_code == 400


@pytest.mark.parametrize("roles", [("rgb", "dsm"), ("dsm", "rgb")])
def test_rgb_preview_and_stacking_are_independent_of_import_completion(client, observation, tmp_path, roles):
    ws = client.app.state.workspace
    obs = observation["observation"]["id"]
    for role in roles:
        path = tmp_path / f"中文 {role}.tif"
        count = 3 if role == "rgb" else 1
        with rasterio.open(path, "w", driver="GTiff", count=count, width=32, height=32,
                           dtype="uint8", crs="EPSG:32650",
                           transform=from_origin(500000, 3300000, .1, .1)) as dst:
            dst.write(np.full((count, 32, 32), 127, dtype=np.uint8))
        job = submit_import(ws, client.app.state.jobs, ImportInput(path=str(path), observation_id=obs),
                            data_role=role)
        assert wait_job(client, job["id"])["state"] == "succeeded"
    records = ws.list("dataset", obs)
    by_role = {item["data"]["meta"]["data_role"]: item for item in records}
    rgb, dsm = by_role["rgb"], by_role["dsm"]
    assert rgb["data"]["style"]["order"] > dsm["data"]["style"]["order"]
    # Old projects can still put DSM first; previews must remain RGB regardless.
    arrange_raster_layers(ws, obs, [dsm["id"], rgb["id"]])
    stats = client.get("/api/v1/observation-stats").json()[0]
    assert stats["thumbnail_dataset_id"] == rgb["id"]
    repaired = arrange_raster_layers(ws, obs, [rgb["id"], dsm["id"]])
    assert repaired[0]["data"]["style"]["order"] > repaired[1]["data"]["style"]["order"]
    with pytest.raises(UserError, match="全部影像"):
        arrange_raster_layers(ws, obs, [rgb["id"], rgb["id"]])


def test_agent_imported_plots_emit_domain_change(client, observation, tmp_path):
    vector_regression(client, observation, tmp_path)
    ws = client.app.state.workspace
    events = client.app.state.events.after(0)
    matching = [item for item in events if item["event"] == "domain.changed"]
    assert matching and matching[-1]["data"]["observation_id"] == observation["observation"]["id"]
    assert matching[-1]["data"]["revision"] == 1
    assert len(ws.list("observation")) == 1
