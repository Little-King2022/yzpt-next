"""Scientific contracts and source boundaries; synthetic unit fixtures only."""

import json
import threading
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.agent.native import native_environment
from app.core import Access, Settings, UserError
from app.cv import image_study as studies
from app.cv.dataset import file_digest
from app.cv.image_study_runner import loading_issues, morphology
from app.cv.image_study_stats import analyze, repeated_table
from app.cv.workspace import ModelOpsWorkspace


def source(tmp_path, rows):
    root = tmp_path / "中文 数据"
    root.mkdir(exist_ok=True)
    (root / "metadata.json").write_text(json.dumps(rows), "utf-8")
    for name in rows["file_name"]:
        if ".." not in name:
            (root / name).write_bytes(b"source identity fixture")
    return studies.ImageSeriesSource(source_dir=str(root), metadata_file="metadata.json")


def test_checkpoint_migration_never_allows_missing_feature_weights():
    prefix = "model.pixel_level_module.encoder.swin."
    loading = {"missing_keys": [prefix + "layernorm.bias", prefix + "layernorm.weight"],
               "unexpected_keys": [prefix + "encoder.layers.0.blocks.0.attention.self.relative_position_index"]}
    assert loading_issues(loading, "SwinBackbone") == {}
    assert loading_issues(loading, "OtherBackbone")
    loading["missing_keys"].append(prefix + "encoder.layers.0.blocks.0.attention.q_proj.weight")
    assert loading_issues(loading, "SwinBackbone")["missing_keys"] == [loading["missing_keys"][-1]]
    assert loading_issues({"mismatched_keys": ["weight"]}, "SwinBackbone")


def test_study_publication_does_not_reuse_job_primary_key(tmp_path):
    from app.cv.service import publish_cv

    ws = ModelOpsWorkspace(Settings(tmp_path / "settings")).ensure()
    job = ws.add("job", {"params": {}, "state": "running"})
    folder = ws.require() / "results" / "image-studies" / job["id"]
    folder.mkdir(parents=True)
    payload = studies._finish(ws.require(), folder, {
        "id": job["id"], "name": "Publication contract", "kind": "extraction", "created_at": "now"})
    with ws.session() as session:
        publish_cv(ws, session, job["id"], job["data"], payload)
    assert payload["study"]["id"] != job["id"]
    assert studies.read_study(ws, payload["study"]["id"]).name == "Publication contract"
    assert json.loads((folder / "study.json").read_text("utf-8"))["files"] == payload["files"]
    ws.close()


def test_metadata_columns_and_chinese_paths(tmp_path):
    body = source(tmp_path, {"file_name": ["一.png", "二.png"], "plant_id": [1, 1],
                             "ecotype": ["a", "a"], "days_after_sowing": [0.5, 1]})
    result = studies.inspect_series(body)
    assert (result["image_count"], result["subject_count"], result["time_count"]) == (2, 1, 2)
    assert result["balanced"] is True
    assert studies.read_series(body)[0]["subject"] == "1"


@pytest.mark.parametrize("change,code", [
    ({"file_name": ["../outside.png", "二.png"]}, "unsafe_path"),
    ({"days_after_sowing": [1, 1]}, "image_series_duplicate"),
    ({"ecotype": ["a", "b"]}, "image_series_group"),
])
def test_invalid_design_and_source_escape(tmp_path, change, code):
    body = source(tmp_path, {"file_name": ["一.png", "二.png"], "plant_id": [1, 1],
                             "ecotype": ["a", "a"], "days_after_sowing": [0.5, 1]} | change)
    with pytest.raises(UserError) as error:
        studies.read_series(body)
    assert error.value.code == code


def test_morphology_overlap_and_perimeter_are_explicit():
    masks = np.zeros((2, 10, 10), dtype=bool)
    masks[0, 2:6, 2:6] = True
    masks[1, 4:8, 4:8] = True
    union = morphology(masks, 0.1, "union_arc")
    historical = morphology(masks, 0.1, "xor_boundary_pixels")
    assert union["leaf_count"] == 2
    assert union["projected_leaf_area"] == pytest.approx(0.28)
    assert historical["projected_leaf_area"] == pytest.approx(0.24)
    assert union["average_leaf_area"] == pytest.approx(0.16)
    assert union["overlap_pixels"] == 4
    assert union["qc"] == "overlapping_instances"
    assert union["perimeter"] != historical["perimeter"]
    empty = morphology(masks[:0], 0.1, "union_arc")
    assert empty["projected_leaf_area"] is None
    assert empty["qc"] == "empty_segmentation"


def design():
    rng = np.random.default_rng(13)
    rows = []
    for group, n in (("a", 3), ("b", 4)):
        for plant in range(n):
            effect = float(rng.normal(0, 0.2))
            for time in (0.5, 1, 1.5, 2, 2.5, 3):
                value = time + (group == "b") * 2 + effect + float(rng.normal(0, 0.1))
                rows.append({"subject": f"{group}{plant}", "group": group, "time": time,
                             **{trait: value for trait in studies.TRAITS}})
    return pd.DataFrame(rows)


def test_daily_missing_observation_is_not_silently_averaged():
    frame = design().drop(index=0)
    with pytest.raises(UserError, match="不完整"):
        repeated_table(frame, "projected_leaf_area", time_bin="day", missing="error")
    reduced, excluded, counts = repeated_table(frame, "projected_leaf_area", time_bin="day",
                                              missing="complete_subjects")
    assert excluded == ["a0"]
    assert counts.to_dict() == {"a": 2, "b": 4}
    assert len(reduced) == 18


def test_analysis_uses_plants_not_images_and_preserves_evidence(tmp_path):
    frame = design()
    frame["qc"] = "ok"
    frame["overlap_pixels"] = 0
    frame.loc[0, ["qc", "overlap_pixels"]] = ["overlapping_instances", 3]
    extraction = tmp_path / "extraction"
    extraction.mkdir()
    csv = extraction / "phenotypes.csv"
    frame.to_csv(csv, index=False)
    folder = tmp_path / "分析输出"
    folder.mkdir()
    params = {"_job_id": "job", "name": "Synthetic contract", "source_study_id": "extraction",
              "request": {"trait": "projected_leaf_area"}, "source": {
                  "files": ["extraction/phenotypes.csv"], "summary": {"csv_sha256": file_digest(csv)},
                  "recipe": {"request": {"time_column": "time", "pixel_size_cm": 0.03}}}}
    view = analyze(tmp_path, folder, params, lambda *_: None, threading.Event())
    report = view["summary"]
    assert report["subject_counts"] == {"a": 3, "b": 4}
    assert len(pd.read_csv(folder / "subject_means.csv")) == 7
    assert report["time_count"] == 6
    assert report["quality"]["overlapping_image_count"] == 1
    assert report["quality"]["overlap_pixels_total"] == 3
    assert report["quality"]["missing_by_trait"]["projected_leaf_area"] == 0
    assert report["tukey_kramer"][0]["p_tukey"] < 0.05
    assert report["anova"][0]["DF2"] == 5
    assert 0 < report["anova"][1]["p_GG_corr"] < 1e-10
    assert len(list(folder.glob("*.png"))) == 7
    assert {r["Source"] for r in report["anova"]} == {"group", "time", "Interaction"}
    csv.write_text("changed", "utf-8")
    with pytest.raises(UserError, match="已改变"):
        analyze(tmp_path, folder, params, lambda *_: None, threading.Event())


def test_reproduction_rejects_changed_implementation(tmp_path):
    ws = ModelOpsWorkspace(Settings(tmp_path / "settings")).ensure()
    record = ws.add("cv_image_study", {"name": "test", "kind": "extraction", "created_at": "now",
                                     "recipe": {"implementation_sha256": "old"}})
    ws.update("cv_image_study", record["id"], record["data"] | {"id": record["id"]})
    body = studies.ImageSeriesSource(source_dir=str(tmp_path), metadata_file="meta.json")
    with pytest.raises(UserError, match="实现已改变"):
        studies.reproduce(ws, None, record["id"], body)
    ws.close()


def test_native_environment_keeps_account_without_credentials(monkeypatch):
    monkeypatch.setenv("USERNAME", "researcher")
    monkeypatch.setenv("LOGNAME", "researcher")
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")
    env = native_environment()
    assert env["USERNAME"] == env["LOGNAME"] == "researcher"
    assert "OPENAI_API_KEY" not in env


def test_study_tools_respect_read_only_and_vision(tmp_path):
    from app.capabilities.cv_model_ops import cv_model_ops_tools

    settings = Settings(tmp_path)
    readonly = cv_model_ops_tools(settings, read_only=True).tools
    assert {"inspect_image_series", "read_image_study", "read_cv_reference"} <= set(readonly)
    assert not {"extract_image_series", "analyze_image_series", "reproduce_image_series", "view_image_study_plot"} & set(readonly)
    writable = cv_model_ops_tools(settings, vision=True).tools
    assert {"extract_image_series", "analyze_image_series", "reproduce_image_series", "view_image_study_plot"} <= set(writable)


def test_reference_preserves_searchable_lines_and_offsets(tmp_path):
    from app.capabilities.cv_model_ops import cv_model_ops_tools

    text = "line one\nthreshold = 0.8\n" + "data\n" * 100
    (tmp_path / "reference.py").write_text(text, "utf-8")
    access = Access()
    access.grant_source(str(tmp_path))
    ctx = SimpleNamespace(deps=SimpleNamespace(check_binding=lambda: None, access=access))
    reader = cv_model_ops_tools(Settings(tmp_path), read_only=True).tools["read_cv_reference"].function
    result = reader(ctx, str(tmp_path), "reference.py", offset=0, limit=100, page=1)
    assert "next_offset: 100" in result
    assert "threshold = 0.8" in result.splitlines()
    assert result.endswith(text[:100])


def test_study_file_reader_is_limited_to_registered_text(tmp_path):
    from pydantic_ai import ModelRetry

    from app.capabilities.cv_model_ops import cv_model_ops_tools

    ws = ModelOpsWorkspace(Settings(tmp_path / "settings")).ensure()
    text = "subject,overlap_pixels\n1,29\n"
    (ws.require() / "results/qc.csv").write_text(text, "utf-8")
    record = ws.add("cv_image_study", {"name": "QC contract", "kind": "extraction", "created_at": "now",
                                      "files": ["results/qc.csv"]})
    ws.update("cv_image_study", record["id"], record["data"] | {"id": record["id"]})
    ctx = SimpleNamespace(deps=SimpleNamespace(check_binding=lambda: None, workspace=ws))
    reader = cv_model_ops_tools(Settings(tmp_path), read_only=True).tools["read_image_study_file"].function
    assert reader(ctx, record["id"], "results/qc.csv", offset=0, limit=100).endswith(text)
    with pytest.raises(ModelRetry, match="文本或表格"):
        reader(ctx, record["id"], "../secret.csv", offset=0, limit=100)
    ws.close()


def test_pairwise_reader_cannot_substitute_an_adjacent_pair(tmp_path):
    from pydantic_ai import ModelRetry

    from app.capabilities.cv_model_ops import cv_model_ops_tools

    ws = ModelOpsWorkspace(Settings(tmp_path / "settings")).ensure()
    record = ws.add("cv_image_study", {"name": "Pair binding contract", "kind": "analysis", "created_at": "now",
        "summary": {"trait": "projected_leaf_area", "time_bin": "observation", "tukey_kramer": [
            {"A": "group_a", "B": "group_b", "p_tukey": 0.3},
            {"A": "group_c", "B": "group_b", "p_tukey": 0.02}]}})
    ws.update("cv_image_study", record["id"], record["data"] | {"id": record["id"]})
    ctx = SimpleNamespace(deps=SimpleNamespace(check_binding=lambda: None, workspace=ws))
    reader = cv_model_ops_tools(Settings(tmp_path), read_only=True).tools["read_image_study_comparison"].function
    result = reader(ctx, record["id"], "group_b", "group_a")
    assert result["comparison"] == {"A": "group_a", "B": "group_b", "p_tukey": 0.3}
    assert result["significant"] is result["equivalence_test"] is False
    assert reader(ctx, record["id"], "group_c", "group_b")["significant"] is True
    with pytest.raises(ModelRetry, match="没有该组别配对"):
        reader(ctx, record["id"], "group_a", "unknown")
    ws.close()


def test_classic_routes_share_grants_and_published_records(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api import create_app
    from app.cv.service import publish_cv

    monkeypatch.setenv("YZPT_CONFIG", str(tmp_path / "config"))
    monkeypatch.setenv("YZPT_CV_RUNTIME", str(tmp_path / "no-runtime"))
    app = create_app("test-token", "desktop-test", Settings(tmp_path / "settings"))
    body = source(tmp_path, {"file_name": ["一.png"], "plant_id": [1],
                             "ecotype": ["a"], "days_after_sowing": [0.5]})
    with TestClient(app, headers={"Authorization": "Bearer test-token"}) as client:
        route = "/api/v1/cv/image-studies"
        assert client.post(route + ":inspect", json=body.model_dump()).status_code == 403
        app.state.access.grant_source(body.source_dir)
        assert client.post(route + ":inspect", json=body.model_dump()).json()["image_count"] == 1
        ws = app.state.modelops_workspace.ensure()
        report = {"id": "study", "name": "Contract fixture", "kind": "extraction", "created_at": "now",
                  "files": ["results/contract.csv"], "image_count": 1}
        target = ws.require() / "results/contract.csv"
        target.write_text("unit,value\nplant,1\n", "utf-8")
        with ws.session() as session:
            publish_cv(ws, session, "study", {"params": {}}, {"op": "image_study", "study": report})
        assert client.get(route).json()[0]["id"] == "study"
        assert client.get(route + "/study").json()["name"] == "Contract fixture"
        assert client.get(route + "/study/file", params={"path": "results/contract.csv"}).status_code == 200
        assert client.get(route + "/study/file", params={"path": "../secret"}).status_code == 404
