# SPDX-License-Identifier: AGPL-3.0-only
from concurrent.futures import ThreadPoolExecutor


def test_atomic_code_allocation_and_deleted_reservations(client):
    def create(_):
        response = client.post("/api/v1/experiments", json={"name": "并发实验"})
        assert response.status_code == 200
        return response.json()

    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(create, range(8)))
    assert {record["code"] for record in records} == {f"T{number:02d}" for number in range(1, 9)}
    first = next(record for record in records if record["code"] == "T01")
    assert client.delete("/api/v1/experiments/" + first["id"]).status_code == 200
    assert create(None)["code"] == "T09"
    record = records[-1]
    updated = client.put("/api/v1/experiments/" + record["id"], json={"name": "更名"})
    assert updated.json()["code"] == record["code"]
