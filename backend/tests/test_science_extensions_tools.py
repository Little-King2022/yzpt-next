"""Small contract checks complement real-data Job and live-model acceptance."""

import json

from app.capabilities.science_extensions import science_extension_tools


def test_new_scientific_tools_are_discoverable_and_read_only_has_no_writes(client):
    read_only = set(science_extension_tools(read_only=True).tools)
    assert read_only == {"read_legacy_model_algorithms", "read_pointcloud_input", "read_scientific_results"}
    assert {"submit_legacy_model_analysis", "submit_pointcloud_traits", "submit_raster_regression"} <= set(
        science_extension_tools().tools
    )
    response = client.get("/api/v1/agent/library")
    assert response.status_code == 200, response.text
    names = {entry["name"] for entry in response.json()["entries"]}
    assert {"migrated-models", "pointcloud-leaf", "raster-regression",
            "submit_legacy_model_analysis", "submit_pointcloud_traits", "submit_raster_regression"} <= names
    assert client.get("/api/v1/pointcloud/traits").json() == []
    assert client.get("/api/v1/raster-regressions").json() == []


def test_mcp_new_scientific_contracts_are_typed_and_have_no_discovery_side_effect(client):
    headers = {"Accept": "application/json, text/event-stream", "Host": "127.0.0.1:8000"}
    response = client.post("/api/v1/mcp/", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
    })
    assert response.status_code == 200, response.text
    tools = {item["name"]: item for item in response.json()["result"]["tools"]}
    for name in ("submit_legacy_model_analysis", "submit_pointcloud_traits", "submit_raster_regression"):
        fields = tools[name]["inputSchema"]["properties"]
        assert {"request", "binding", "operation_key"} <= fields.keys()
    assert "observation_revision" in tools["submit_legacy_model_analysis"]["inputSchema"]["properties"]
    metadata = client.get("/api/v1/phenotyping/legacy-models").json()
    assert {row["id"] for row in metadata} == {
        "tiller_count", "disease_detection", "insect_detection", "phenology_stage", "growth_stage", "lodging",
        "semantic_coverage",
    }
    assert {row["output_kind"] for row in metadata} == {
        "detection", "classification", "heuristic_mask", "semantic_coverage",
    }
    result = client.post("/api/v1/mcp/", headers=headers, json={
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "discover_capabilities", "arguments": {}},
    })
    assert result.status_code == 200
    assert "science_extensions" in json.dumps(result.json())
    assert client.app.state.jobs.list() == []
