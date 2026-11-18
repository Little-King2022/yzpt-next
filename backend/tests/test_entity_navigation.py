def test_entity_links_resolve_authoritative_context_and_preserve_history(client, observation):
    ws = client.app.state.workspace
    obs = observation["observation"]
    experiment = observation["experiment"]
    project = ws.list("project")[0]
    field = observation["field"]
    dataset = ws.add("dataset", {"kind": "table"}, obs["id"])
    analysis = ws.add("analysis", {"request": {"observation_ids": [obs["id"]]}, "files": ["inputs.json"]})
    report = ws.add("report", {"analysis_ids": [analysis["id"]], "files": ["report.docx"]})
    job = ws.add("job", {"state": "failed"})

    def target(kind, identifier, **params):
        response = client.get(f"/api/v1/navigation/{kind}/{identifier}", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    assert target("field", field["id"])["observation_id"] == obs["id"]
    table = target("dataset", dataset["id"], workspace_id=project["id"])
    assert (table["page"], table["dataset_id"], table["experiment_id"]) == (
        "table", dataset["id"], experiment["id"],
    )
    assert target("analysis", analysis["id"])["result_id"] == analysis["id"]
    assert target("report", report["id"])["report_id"] == report["id"]
    assert target("job", job["id"])["job_id"] == job["id"]
    assert client.get(f"/api/v1/navigation/dataset/{dataset['id']}",
                      params={"workspace_id": "another-project"}).status_code == 409
    ws.delete("observation", obs["id"], cascade=True)
    assert client.get(f"/api/v1/navigation/dataset/{dataset['id']}").status_code == 404
    frozen = target("report", report["id"])
    assert frozen["observation_id"] is None
    assert frozen["files"] == ["report.docx"]


def test_metadata_saving_requires_matching_revision_when_provided(client, observation):
    previous = observation["experiment"]
    uri = f"/api/v1/experiments/{previous['id']}"
    result = client.put(uri, headers={"If-Match": previous["updated_at"]}, json={"name": "新名称"})
    assert result.status_code == 200
    stale = client.put(uri, headers={"If-Match": previous["updated_at"]}, json={"name": "旧草稿"})
    assert stale.status_code == 409
    assert client.app.state.workspace.get("experiment", previous["id"])["name"] == "新名称"
