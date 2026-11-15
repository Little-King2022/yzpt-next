# SPDX-License-Identifier: AGPL-3.0-only
from test_plots import save_payload


def test_custom_fields_and_authoritative_validation(client, observation):
    definition = {"key": "height_cm", "label": "株高 / cm", "type": "number", "required": True}
    assert client.post("/api/v1/plot-fields", json=definition).status_code == 200
    assert client.post("/api/v1/plot-fields", json=definition).status_code == 400
    payload = save_payload(client, observation)
    response = client.post("/api/v1/plots:batch", json=payload)
    assert response.json()["code"] == "required_plot_field"
    for feature in payload["features"]:
        feature["properties"]["height_cm"] = "invalid"
    assert client.post("/api/v1/plots:batch", json=payload).json()["code"] == "invalid_plot_field"
    for feature in payload["features"]:
        feature["properties"]["height_cm"] = 30
    assert client.post("/api/v1/plots:batch", json=payload).status_code == 200


def test_view_state_and_seed(client, observation):
    state = {
        "observation_id": observation["observation"]["id"],
        "dataset_id": "",
        "vector_style": {"mode": "single"},
        "map_view": {"center": [0, 0], "resolution": 1},
    }
    assert client.put("/api/v1/view-state", json=state).status_code == 200
    assert client.get("/api/v1/view-state").json() == state
    assert {"code": "320682", "name": "如皋市"} in client.get("/api/v1/districts").json()
    assert client.get("/api/v1/about").json()["license"] == "AGPL-3.0-only"


def test_structured_parameters_participate_in_inheritance(client):
    experiment = client.post(
        "/api/v1/experiments",
        json={"name": "参数实验", "code": "PARAM", "soil": {"ph": 6.8, "type": "silt"}},
    ).json()
    sensor = client.get("/api/v1/sensors").json()[0]
    observation = client.post(
        "/api/v1/observations",
        json={
            "experiment_id": experiment["id"],
            "code": "R01",
            "name": "参数观测",
            "observed_at": "2026-11-10T00:00:00Z",
            "sensor_profile_id": sensor["id"],
            "params_override": {"soil": {"ph": 6.2}},
        },
    ).json()
    result = client.get(f"/api/v1/effective-params/observation/{observation['id']}").json()
    assert result["values"]["soil"] == {"ph": 6.2, "type": "silt"}
    assert result["sources"]["soil.type"] == "experiment"
    assert result["sources"]["soil.ph"] == "observation"
    assert (
        client.get("/api/v1/workspace").json()["project"]["data"]["default_params"]["soil"]["ph"]
        == 7
    )
