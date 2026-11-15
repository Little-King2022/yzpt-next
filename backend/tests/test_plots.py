# SPDX-License-Identifier: AGPL-3.0-only
import pytest


def template_payload(**changes):
    return {
        "name": "测试模板",
        "rows": 2,
        "columns": 3,
        "width": 2,
        "height": 5,
        "gap_x": 1,
        "gap_y": 1,
        "angle": 23,
        "origin_x": 500000,
        "origin_y": 3300000,
        "crs": "EPSG:32650",
    } | changes


def save_payload(client, observation):
    collection = client.post("/api/v1/plot-templates", json=template_payload()).json()
    return collection | {
        "observation_id": observation["observation"]["id"],
        "field_id": observation["field"]["id"],
    }


def test_template_save_reopen_and_apply(client, observation):
    payload = save_payload(client, observation)
    # Drawn before the first field exists; saving adopts the newly allocated field.
    for feature in payload["features"]:
        feature["properties"]["field_id"] = ""
    result = client.post("/api/v1/plots:batch", json=payload)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["features"][0]["properties"]["plot_code"] == "320682RGT01F01P001"
    assert data["features"][0]["properties"]["area_m2"] == pytest.approx(10)
    assert data["revision"] == 1
    assert client.post("/api/v1/plots:batch", json=payload).status_code == 409
    root = client.app.state.workspace.require()
    client.post("/api/v1/workspace/close")
    client.post("/api/v1/workspace/open", json={"path": str(root)})
    assert (
        client.get("/api/v1/plots", params={"observation_id": payload["observation_id"]}).json()
        == data
    )
    second = client.post(
        "/api/v1/observations",
        json={
            "experiment_id": observation["experiment"]["id"],
            "code": "R02",
            "name": "第二次",
            "observed_at": "2026-11-11T00:00:00Z",
            "sensor_profile_id": observation["sensor"]["id"],
        },
    ).json()
    applied = client.post(
        "/api/v1/plots:apply",
        json={
            "source_observation_id": payload["observation_id"],
            "target_observation_id": second["id"],
        },
    )
    assert applied.status_code == 200, applied.text
    assert [f["properties"]["plot_code"] for f in applied.json()["features"]] == [
        f["properties"]["plot_code"] for f in data["features"]
    ]
    assert applied.json()["features"][0]["id"] != data["features"][0]["id"]


def test_overlap_atomic(client, observation):
    payload = save_payload(client, observation)
    payload["features"][1]["geometry"] = payload["features"][0]["geometry"]
    response = client.post("/api/v1/plots:batch", json=payload)
    assert response.status_code == 409
    assert response.json()["code"] == "overlapping_plots"
    assert not client.get(
        "/api/v1/plots", params={"observation_id": payload["observation_id"]}
    ).json()["features"]
    assert (
        client.post("/api/v1/plots:batch", json=payload | {"ignore_overlaps": True}).status_code
        == 200
    )


def test_invalid_geometry_rollback(client, observation):
    payload = save_payload(client, observation)
    payload["features"][0]["geometry"]["coordinates"] = [[[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]]
    assert client.post("/api/v1/plots:batch", json=payload).status_code == 400
    assert not client.get(
        "/api/v1/plots", params={"observation_id": payload["observation_id"]}
    ).json()["features"]


def test_preserve_code_on_experiment_change(client, observation):
    payload = save_payload(client, observation)
    first = client.post("/api/v1/plots:batch", json=payload).json()
    experiment = observation["experiment"]
    assert (
        client.put(
            f"/api/v1/experiments/{experiment['id']}", json={"code": "RENAMED", "name": "更名实验"}
        ).status_code
        == 200
    )
    second_payload = {key: value for key, value in first.items() if key != "warnings"} | {
        "observation_id": payload["observation_id"],
        "field_id": payload["field_id"],
    }
    result = client.post("/api/v1/plots:batch", json=second_payload)
    assert result.status_code == 200, result.text
    assert result.json()["features"][0]["properties"]["plot_code"] == "320682RGT01F01P001"


@pytest.mark.parametrize(
    "changes",
    [{"rows": 100, "columns": 100}, {"crs": "EPSG:4326"}, {"crs": "invalid"}, {"width": -1}],
)
def test_template_rejects_invalid(client, changes):
    assert client.post("/api/v1/plot-templates", json=template_payload(**changes)).status_code in (
        400,
        422,
    )


def test_draft_persistence(client, observation):
    collection = client.post("/api/v1/plot-templates", json=template_payload()).json()
    identifier = observation["observation"]["id"]
    assert (
        client.put(f"/api/v1/drafts/{identifier}", json={"collection": collection}).status_code
        == 200
    )
    assert client.get(f"/api/v1/drafts/{identifier}").json() == collection


def test_stats_and_cascade_delete(client, observation):
    payload = save_payload(client, observation)
    assert client.post("/api/v1/plots:batch", json=payload).status_code == 200
    observation_id = observation["observation"]["id"]
    stats = {
        item["observation_id"]: item for item in client.get("/api/v1/observation-stats").json()
    }
    assert stats[observation_id]["plots"] == 6
    assert stats[observation_id]["rasters"] == 0
    assert client.delete(f"/api/v1/observations/{observation_id}").status_code == 409
    experiment_id = observation["experiment"]["id"]
    preview = client.get(f"/api/v1/experiments/{experiment_id}/delete-preview").json()
    assert preview == {"deleted": False, "observations": 1, "datasets": 0, "plots": 6}
    result = client.delete(f"/api/v1/experiments/{experiment_id}", params={"cascade": True})
    assert result.status_code == 200, result.text
    assert result.json()["plots"] == 6
    assert client.get("/api/v1/observations").json() == []
    assert client.get("/api/v1/observation-stats").json() == []


def test_preferences_round_trip(client):
    saved = client.put(
        "/api/v1/settings", json={"preferences": {"panels": {"inspector": False}}}
    ).json()
    assert saved["preferences"] == {"panels": {"inspector": False}}
    assert client.get("/api/v1/settings").json()["preferences"]["panels"]["inspector"] is False
