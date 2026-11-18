from __future__ import annotations

import csv
import json
from collections import Counter

import numpy as np
from conftest import wait_job
from shapely.geometry import box, mapping
from test_phenotyping import write_rgb

from app.core import now, uid
from app.db import Entity
from app.phenotyping import file_hash
from app.plot_dependencies import geometry_version
from app.plots import Plots
from app.raster_regression.samples import freeze_samples
from app.raster_regression.schemas import RasterRegressionRequest


def test_geometry_version_includes_crs():
    geometry = mapping(box(500000, 3299996, 500004, 3300000))
    assert geometry_version(geometry, "EPSG:32650") != geometry_version(geometry, "EPSG:32651")


def test_trial_workflow_frozen_sources_assignment_qc_report_and_recovery(client, observation):
    def rest(method, path, body=None, headers=None, status=200):
        response = client.request(method, "/api/v1" + path, json=body, headers=headers)
        assert response.status_code == status, response.text
        return response.json()

    ws = client.app.state.workspace
    first = observation["observation"]["id"]
    trial = observation["experiment"]["id"]
    field = observation["field"]["id"]
    second = rest("POST", "/observations", {
        "experiment_id": trial, "name": "第二期", "observed_at": "2026-11-12T00:00:00Z",
        "sensor_profile_id": observation["sensor"]["id"],
    })["id"]
    features = [{"type": "Feature", "geometry": mapping(box(x, 3299996, x + 4, 3300000)),
                 "properties": {"variety": "来源品种"}}
                for x in (500000, 500004, 500008)]
    request = {"observation_id": first, "field_id": field, "type": "FeatureCollection",
               "crs": "EPSG:32650", "revision": 0, "features": features}
    saved = rest("POST", "/plots:batch", request)
    rest("POST", "/plots:apply", {"source_observation_id": first, "target_observation_id": second})
    codes = [feature["properties"]["plot_code"] for feature in saved["features"]]
    raster_ids = []
    for index, oid in enumerate((first, second)):
        relative = f"rasters/中文 源影像{index}.tif"
        rgb = np.tile(np.array([30, 10, 10], dtype="uint16")[:, None, None], (1, 4, 12))
        rgb[:, :, 4:] = np.array([10, 30, 10])[:, None, None]
        write_rgb(ws.require() / relative, rgb)
        raster = ws.add("dataset", {"kind": "raster", "name": f"源影像{index}", "path_rel": relative,
            "meta": {"count": 3, "bands": [{"index": number, "role": role}
                for number, role in enumerate(("red", "green", "blue"), 1)]}}, oid)
        raster_ids.append(raster["id"])
    layout_request = {"experiment_id": trial, "reference_id": first, "observation_ids": [first, second]}
    draft = rest("POST", "/workflow/layout/preview", layout_request)
    assert draft["counts"] == {"trial_plots": 3, "observation_plots": 6, "unresolved": 0}
    layout = rest("POST", "/workflow/layout", layout_request | {"token": draft["token"]})
    assert rest("POST", "/workflow/layout", layout_request | {"token": draft["token"]})["id"] == layout["id"]
    assert not ws.list("trial_assignment", trial)

    def table(filename, headings, records, encoding="utf-8-sig"):
        relative = f"tables/{filename}.csv"
        with (ws.require() / relative).open("w", encoding=encoding, newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(headings)
            writer.writerows(records)
        return ws.add("dataset", {"kind": "table", "format": "csv", "path_rel": relative, "name": filename,
                                  "meta": {"columns": headings}}, first)["id"]

    fields = ["plot_code", "material_id", "material_name", "replicate", "entry_role", "treatment"]
    design = table("田间 设计", fields, [
        [codes[0], "A", "零对照", "1", "check", "同处理"],
        [codes[1], "B", "试验材料", "1", "test", "同处理"],
        [codes[2], "B", "试验材料", "2", "test", "同处理"],
    ], encoding="gb18030")
    mapped = {"experiment_id": trial, "dataset_id": design, "columns": {key: key for key in fields},
              "encoding": "gb18030"}
    design_preview = rest("POST", "/workflow/design/preview", mapped)
    assert design_preview["blocked"] == 0 and not ws.list("trial_assignment", trial)
    assignment = rest("POST", "/workflow/design", mapped | {"token": design_preview["token"]})
    assert len(assignment["data"]["records"]) == 3

    items = [{"observation_id": oid, "dataset_id": image, "algorithms": ["coverage", "exg"]}
             for oid, image in zip((first, second), raster_ids, strict=True)]
    body = {"experiment_id": trial, "items": items}
    preview = rest("POST", "/workflow/batch/preflight", body)
    blocked = rest("POST", "/workflow/batch/preflight", body | {
        "items": [items[0], items[1] | {"algorithms": ["ndvi"]}],
    })
    assert [entry["state"] for entry in blocked] == ["ready", "blocked"]
    assert blocked[1]["code"] == "missing_bands"
    body["tokens"] = {item["observation_id"]: item["token"] for item in preview}
    batch = rest("POST", "/workflow/batch", body, {"Idempotency-Key": "same-request"})
    assert rest("POST", "/workflow/batch", body, {"Idempotency-Key": "same-request"})["id"] == batch["id"]
    assert rest("POST", f"/workflow/batch/{batch['id']}/resume")["id"] == batch["id"]
    job_ids = [row["job_id"] for row in batch["data"]["items"]]
    for identifier in job_ids:
        job = wait_job(client, identifier)
        assert job["state"] == "succeeded", job["message"]
    matrix = rest("GET", f"/workflow/matrix?experiment_id={trial}")
    assert len(matrix) == 4 and all(cell["requested"] == cell["valid"] == 3 for cell in matrix)
    row = next(row for row in rest("GET", f"/phenotyping/measurements?job_id={job_ids[0]}")
               if row["plot_code"] == codes[1] and row["trait"] == "coverage")
    assert row["value"] == 100 and row["sampling_crs"] == "EPSG:32650"
    assert row["sampling_geometry"] and row["geometry_version"]
    trait = row["analysis_key"]
    result_set = rest("POST", "/workflow/result-set", {"experiment_id": trial, "job_ids": job_ids})
    selection_request = {"observation_ids": [first, second], "result_set_id": result_set["id"],
                         "rules": [{"trait": trait, "minimum": 50}], "title": "隔离夹具鉴选"}
    selected = rest("POST", "/workflow/selection", selection_request)
    entries = rest("GET", f"/workflow/selection/{selected['id']}")["data"]["entries"]
    assert Counter(entry["decision"] for entry in entries) == {"candidate": 2, "reject": 2}
    rest("POST", "/workflow/selection", selection_request | {"comparison_axis": "growth_stage"}, status=400)
    for oid in (first, second):
        ws.update("observation", oid, {"growth_stage": "拔节"})
    stage = rest("POST", "/workflow/selection", selection_request | {"comparison_axis": "growth_stage"})
    stage_entries = rest("GET", f"/workflow/selection/{stage['id']}")["data"]["entries"]
    assert len(stage_entries) == 2 and all(entry["growth_stage"] == "拔节" for entry in stage_entries)
    stage_summary = next(entry for entry in stage_entries if entry["decision"] == "candidate")["traits"][trait]
    assert stage_summary["independent_replicates"] == stage_summary["n"] == 2
    assert len(stage_summary["rows"]) == 4
    candidate = next(entry for entry in entries if entry["decision"] == "candidate")
    summary = candidate["traits"][trait]
    assert summary["independent_replicates"] == 2 and summary["n"] == 2
    assert summary["control_delta"] == 100 and summary["control_relative"] is None
    decision = rest("POST", f"/workflow/selection/{selected['id']}/decision", {
        "entry_id": candidate["id"], "decision": "keep", "reason": "已核验",
    })
    report_job = rest("POST", "/reports", {"selection_ids": [selected["id"]], "title": "冻结报告"})
    report_job = wait_job(client, report_job["id"])
    assert report_job["state"] == "succeeded", report_job["message"]
    report_id = report_job["result"]["report_id"]
    report = rest("GET", f"/navigation/report/{report_id}")
    assert report["result_id"] == selected["id"] and report["phenotype_tab"] == "selection"
    manifest = next(path for path in report["files"] if path.endswith("evidence.json"))
    evidence = json.loads((ws.require() / manifest).read_text("utf-8"))
    assert evidence["selections"][0]["decisions"][candidate["id"]]["id"] == decision["id"]
    for name, digest in evidence["sha256"].items():
        assert file_hash((ws.require() / manifest).with_name(name)) == digest
    assert {"report.docx", "selection.csv", "plots.geojson", "decisions.png"} <= evidence["sha256"].keys()
    new_decision = rest("POST", f"/workflow/selection/{selected['id']}/decision", {
        "entry_id": candidate["id"], "decision": "review", "reason": "补充复查",
        "previous_id": decision["id"],
    })
    assert new_decision["id"] != decision["id"]
    assert json.loads((ws.require() / manifest).read_text("utf-8")) == evidence

    plot_uid = next(item["uid"] for item in layout["data"]["plots"] if item["code"] == codes[0])
    compared = rest("POST", "/workflow/comparison", {"layout_id": layout["id"], "trial_plot_uid": plot_uid,
        "inputs": [{"observation_id": item["observation_id"], "dataset_id": item["dataset_id"]} for item in items]})
    png = client.get(f"/api/v1/workflow/comparison/{compared['id']}/image/0")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    fields = ["plot_code", "observed_at", "variable_id", "value", "unit", "sample_level", "sample_id", "method"]
    book_id = table("田间 样本", fields, [
        [codes[0], "2026-11-11", "cover", 0, "%", "plant", "1", "现场记录"],
        [codes[0], "2026-11-11", "cover", 0, "%", "plant", "2", "现场记录"],
    ])
    book_body = {"experiment_id": trial, "dataset_id": book_id, "columns": {key: key for key in fields}}
    field_preview = rest("POST", "/workflow/field-book/preview", book_body)
    assert field_preview["blocked"] == 0 and field_preview["records"][0]["value"] == 0
    book = rest("POST", "/workflow/field-book", book_body | {"token": field_preview["token"]})
    pair = rest("POST", "/workflow/field-pairing", {
        "field_book_id": book["id"], "result_set_id": result_set["id"], "variable_id": trait,
        "field_variable_id": "cover", "tolerance_days": 1,
    })
    assert pair["data"]["independent_plots"] <= 1 and pair["data"]["n"] == 2
    regression = freeze_samples(ws, Plots(ws), RasterRegressionRequest(
        observation_id=first, factors=[{"dataset_id": raster_ids[0], "band": 1, "name": "RGB"}],
        samples={"kind": "field_book", "field_book_id": book["id"],
                 "response_field": "cover", "tolerance_days": 1},
    ))
    assert len(regression["rows"]) == 1 and regression["rows"][0]["response"] == 0
    assert regression["rows"][0]["group"].endswith(plot_uid)
    assert len(regression["rows"][0]["source_rows"]) == 2

    saved["features"][0]["properties"]["variety"] = "更正品种"
    rest("POST", "/plots:batch", request | {"revision": saved["revision"], "features": saved["features"]})
    unchanged = rest("GET", f"/phenotyping/measurements?job_id={job_ids[0]}")
    assert all("stale_geometry" not in item["qc"] for item in unchanged)
    assert all(item["plot_properties"]["variety"] == "来源品种" for item in unchanged)
    rest("POST", "/plots:batch", request | {"revision": saved["revision"]}, status=409)
    saved["features"][0]["geometry"] = mapping(box(500001, 3299996, 500004, 3300000))
    rest("POST", "/plots:batch", request | {"revision": saved["revision"] + 1, "features": saved["features"]})
    updated = rest("GET", f"/phenotyping/measurements?job_id={job_ids[0]}")
    assert {item["plot_code"] for item in updated if "stale_geometry" in item["qc"]} == {codes[0]}
    rest("POST", f"/workflow/review/{updated[0]['id']}", {"decision": "excluded", "reason": "已复核"})
    stale = next(item for item in updated if "stale_geometry" in item["qc"])
    rest("POST", f"/workflow/review/{stale['id']}", {"decision": "included", "reason": "核查"}, status=400)
    old = rest("GET", f"/workflow/selection/{selected['id']}?limit=1")
    assert old["data"]["total"] == 4 and len(old["data"]["entries"]) == 1
    updated_collection = rest("GET", f"/plots?observation_id={first}")
    plot = next(item for item in updated_collection["features"] if item["properties"]["plot_code"] == codes[0])
    recoded = rest("POST", "/plots:batch", request | {
        "revision": updated_collection["revision"], "features": updated_collection["features"],
        "recode": {plot["id"]: 51},
    })
    assert next(item for item in recoded["features"] if item["id"] == plot["id"])["properties"]["plot_code"].endswith("P051")
    after_recode = rest("POST", "/workflow/layout/preview", layout_request)
    assert next(item for item in after_recode["plots"] if item["uid"] == plot_uid)["code_history"] == [
        codes[0], codes[0][:-3] + "051",
    ]

    # One unavailable source must not remove a successful local recomputation.
    dataset = ws.get("dataset", raster_ids[1])
    ws.update("dataset", raster_ids[1], {"path_rel": "rasters/待恢复.tif"})
    partial = rest("POST", "/workflow/batch", {
        "experiment_id": trial, "items": [items[0] | {"plot_ids": [plot["id"]]}, items[1]],
    }, {"Idempotency-Key": "partial-attempt"})
    done, blocked = partial["data"]["items"]
    assert blocked["state"] == "blocked" and blocked["code"] == "input_missing"
    assert wait_job(client, done["job_id"])["state"] == "succeeded"
    matrix = rest("GET", f"/workflow/matrix?experiment_id={trial}")
    coverage_cells = [cell for cell in matrix if cell["observation_id"] == first and cell["analysis_key"] == trait]
    assert {(cell["expected"], cell["requested"]) for cell in coverage_cells} == {(3, 1), (3, 3)}
    ws.update("dataset", raster_ids[1], {"path_rel": dataset["data"]["path_rel"]})
    path = f"/workflow/batch/{partial['id']}/retry"
    attempt = rest("POST", path, headers={"Idempotency-Key": "recover-partial"})
    assert rest("POST", path, headers={"Idempotency-Key": "recover-partial"})["id"] == attempt["id"]
    assert [item["observation_id"] for item in attempt["data"]["items"]] == [second]
    assert wait_job(client, attempt["data"]["items"][0]["job_id"])["state"] == "succeeded"


def test_selection_pages_include_unmeasured_plots(client, observation):
    ws = client.app.state.workspace
    oid, eid = observation["observation"]["id"], observation["experiment"]["id"]
    features = [{"type": "Feature", "geometry": mapping(box(x, 3299999, x + 1, 3300000)), "properties": {}}
                for x in range(500000, 500211)]
    response = client.post("/api/v1/plots:batch", json={
        "observation_id": oid, "field_id": observation["field"]["id"], "type": "FeatureCollection",
        "crs": "EPSG:32650", "revision": 0, "features": features,
    })
    assert response.is_success, response.text
    saved = response.json()
    plot = saved["features"][0]
    with ws.session() as session:
        session.add(Entity(id=uid(), kind="trait_measurement", parent_id=oid, name="覆盖度",
            created_at=now(), updated_at=now(), data={
                "observation_id": oid, "experiment_id": eid, "plot_id": plot["id"],
                "plot_code": plot["properties"]["plot_code"], "trait": "coverage", "unit": "%",
                "value": 0, "job_id": "fixture-only-job", "qc": [], "trait_label": "覆盖度",
                "plot_revision": saved["revision"], "geometry_version": geometry_version(plot["geometry"], saved["crs"]),
            }))
    response = client.post("/api/v1/workflow/selection", json={
        "observation_ids": [oid], "unit": "plot", "rules": [{"trait": "coverage", "minimum": 0}],
    })
    assert response.is_success, response.text
    selection_id = response.json()["id"]
    entries = []
    for offset in (0, 100, 200):
        page = client.get(f"/api/v1/workflow/selection/{selection_id}", params={"offset": offset, "limit": 100})
        assert page.is_success and page.json()["data"]["total"] == 211
        entries.extend(page.json()["data"]["entries"])
    assert len({row["id"] for row in entries}) == 211
    assert Counter(row["decision"] for row in entries) == {"candidate": 1, "review": 210}

