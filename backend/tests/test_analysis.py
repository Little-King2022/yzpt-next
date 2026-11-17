import json
import zipfile

import pytest

from app.analysis import run_analysis, run_report
from app.analysis.schemas import AnalysisRequest, AnalysisView, ReportRequest
from app.analysis.statistics import calculate
from app.core import UserError
from app.services.analysis import prepare_analysis


def measurements(observation_id="o1", date="2025-03-01", offset=0):
    rows = []
    for index in range(5):
        for trait, value in (("exg", index + offset), ("coverage", 10 + 2 * (index + offset))):
            rows.append({
                "id": f"{observation_id}-{index}-{trait}", "observation_id": observation_id,
                "experiment_id": "e1", "observed_at": date, "plot_id": f"{observation_id}-{index}",
                "plot_code": f"320682T01F01P{index + 1:03d}",
                "plot_properties": {"variety": "A" if index < 3 else "B"},
                "trait": trait, "value": value, "unit": "%" if trait == "coverage" else "",
                "job_id": "j1", "plot_revision": 1, "qc": [],
            })
    return rows


OBSERVATIONS = [{"id": "o1", "experiment_id": "e1", "observed_at": "2025-03-01", "plot_revision": 1}]


def test_correlation_pairwise_missing_and_constant():
    request = AnalysisRequest(kind="correlation", observation_ids=["o1"], traits=["exg", "coverage"])
    rows = measurements()
    rows[0]["value"] = None
    result = calculate(request, rows, OBSERVATIONS)
    paired = next(row for row in result.cells if row.x == "exg" and row.y == "coverage")
    assert paired.n == 4
    assert paired.r == pytest.approx(1)
    assert paired.p == pytest.approx(0)
    ranked = calculate(request.model_copy(update={"method": "spearman"}), rows, OBSERVATIONS)
    assert next(row for row in ranked.cells if row.x == "exg" and row.y == "coverage").r == pytest.approx(1)
    for row in rows:
        if row["trait"] == "exg":
            row["value"] = 1
    assert calculate(request, rows, OBSERVATIONS).cells[0].r is None


def test_regression_coefficients_and_in_sample_limit():
    request = AnalysisRequest(kind="regression", observation_ids=["o1"], target="coverage",
                              predictors=["exg"], method="linear")
    result = calculate(request, measurements(), OBSERVATIONS)
    assert result.intercept == pytest.approx(10)
    assert result.coefficients[0].coefficient == pytest.approx(2)
    assert result.r2 == pytest.approx(1)
    assert result.rmse == pytest.approx(0, abs=1e-10)
    assert result.validation == "in_sample"
    assert result.points[2].x == 2
    assert result.points[2].actual == pytest.approx(result.points[2].predicted)
    ridge = calculate(request.model_copy(update={"method": "ridge"}), measurements(), OBSERVATIONS)
    assert 0 < ridge.coefficients[0].coefficient < 2
    assert ridge.points[2].predicted == pytest.approx(14)
    with pytest.raises(UserError, match="样本数量"):
        calculate(request, measurements()[:4], OBSERVATIONS)


def test_trend_aligns_experiment_codes_without_merging_same_date():
    request = AnalysisRequest(kind="trend", observation_ids=["o1", "o2"], traits=["exg"])
    observations = OBSERVATIONS + [{"id": "o2", "experiment_id": "e1", "observed_at": "2025-03-01", "plot_revision": 1}]
    result = calculate(request, measurements() + measurements("o2", offset=1), observations)
    assert len(result.series) == 5
    assert all(len(series.values) == 2 for series in result.series)
    assert len(result.trend_points) == 4
    assert any("未按日期合并" in warning for warning in result.warnings)
    assert result.trend_points[0].mean == pytest.approx(1)


def test_screen_inclusive_bounds_excludes_missing_and_duplicate_rows():
    request = AnalysisRequest(kind="screen", observation_ids=["o1"],
                              filters=[{"trait": "coverage", "minimum": 12, "maximum": 16}])
    rows = measurements()
    rows[5]["value"] = None
    result = calculate(request, rows, OBSERVATIONS)
    assert result.n == 2
    assert result.evaluated_count == 4
    assert result.excluded_count == 1
    with pytest.raises(UserError, match="重复指标"):
        calculate(request, rows + [rows[1]], OBSERVATIONS)


def test_geodetector_quantile_q_and_unit_guard():
    request = AnalysisRequest(kind="geodetector", observation_ids=["o1"], target="coverage",
                              predictors=["exg"], strata_bins=2)
    result = calculate(request, measurements(), OBSERVATIONS)
    assert result.factors[0].q == pytest.approx(0.75)
    assert result.factors[0].strata_count == 2
    rows = measurements()
    rows[0]["unit"] = "different"
    with pytest.raises(UserError, match="单位不一致"):
        calculate(request, rows, OBSERVATIONS)


def test_method_differences_are_visible_and_qc_is_excluded():
    request = AnalysisRequest(kind="correlation", observation_ids=["o1", "o2"],
                              traits=["exg", "coverage"])
    first, second = measurements(), measurements("o2", date="2025-03-02", offset=1)
    for row in first:
        row |= {"algorithm_version": "1.0.0", "input_sha256": "source1",
                "params": {"threshold": 0, "shadow_threshold": 0}}
    for row in second:
        row |= {"algorithm_version": "1.1.0", "input_sha256": "source2",
                "params": {"threshold": 0.1, "shadow_threshold": 5}}
    second[0]["qc"] = ["low_pixel_count"]
    second[1]["qc"] = ["high_invalid_fraction"]
    observations = OBSERVATIONS + [{"id": "o2", "experiment_id": "e1", "observed_at": "2025-03-02", "plot_revision": 1}]
    result = calculate(request, first + second, observations)
    paired = next(row for row in result.cells if row.x == "exg" and row.y == "coverage")
    assert paired.n == 9
    assert result.excluded_count == 1
    assert any("ExG植被阈值不同（0、0.1）" in text for text in result.warnings)
    assert any("不同算法版本" in text for text in result.warnings)
    assert any("2 条测量" in text and "排除" in text for text in result.warnings)


def test_same_plot_mixed_geometry_is_rejected_even_for_history():
    request = AnalysisRequest(kind="correlation", observation_ids=["o1"], traits=["exg", "coverage"],
                              measurement_job_ids=["old", "new"])
    rows = measurements()
    rows[0]["plot_revision"] = 0
    with pytest.raises(UserError) as error:
        calculate(request, rows, OBSERVATIONS)
    assert error.value.code == "measurement_geometry_mismatch"
    rows = measurements()
    rows[0]["geometry_sha256"], rows[1]["geometry_sha256"] = "one", "two"
    with pytest.raises(UserError) as error:
        calculate(request, rows, OBSERVATIONS)
    assert error.value.code == "measurement_geometry_mismatch"


def test_cross_trait_source_and_shadow_population_differences_are_visible():
    request = AnalysisRequest(kind="screen", observation_ids=["o1"],
                              filters=[{"trait": "exg", "minimum": 0},
                                       {"trait": "coverage", "minimum": 0}])
    rows = measurements()
    for row in rows:
        row["input_sha256"] = row["trait"]
        row["params"] = {"shadow_threshold": 0 if row["trait"] == "coverage" else 5}
    result = calculate(request, rows, OBSERVATIONS)
    assert any("来自不同影像" in text for text in result.warnings)
    assert any("有效像元总体不同" in text for text in result.warnings)


def test_custom_formula_identity_is_required_for_cross_observation_comparison():
    request = AnalysisRequest(kind="trend", observation_ids=["o1", "o2"], traits=["band_math"])
    rows = [row | {"trait": "band_math", "unit": "1",
                   "params": {"expression": "b1 + b2", "formula_source": "标定v1"}}
            for row in measurements() if row["trait"] == "exg"]
    second = [row | {"observation_id": "o2", "plot_id": row["plot_id"] + "-2"}
              for row in rows]
    second[0]["params"] = {"expression": "b1 - b2", "formula_source": "标定v1"}
    with pytest.raises(UserError) as error:
        calculate(request, rows + second, OBSERVATIONS)
    assert error.value.code == "measurement_formula_mismatch"
    second[0]["params"] = {"expression": "  b1+b2  ", "formula_source": "标定v2"}
    result = calculate(request, rows + second, OBSERVATIONS)
    assert any("标定依据不同" in text for text in result.warnings)


def test_panicle_model_and_detection_threshold_differences_are_visible():
    request = AnalysisRequest(kind="trend", observation_ids=["o1", "o2"], traits=["panicle_count"])
    rows = [row | {"trait": "panicle_count", "unit": "count", "model": {"sha256": "one"},
                   "params": {"detection_confidence": 0.1, "detection_iou": 0.5}}
            for row in measurements() if row["trait"] == "exg"]
    second = [row | {"observation_id": "o2", "plot_id": row["plot_id"] + "-2",
                     "model": {"sha256": "two"},
                     "params": {"detection_confidence": 0.2, "detection_iou": 0.4}}
              for row in rows]
    result = calculate(request, rows + second, OBSERVATIONS)
    assert any("不同模型校验值" in text for text in result.warnings)
    assert any("检测置信度阈值不同" in text for text in result.warnings)
    assert any("检测重叠阈值不同" in text for text in result.warnings)


def test_prepare_snapshot_selects_job_versions_and_worker_exports(client, observation):
    workspace = client.app.state.workspace
    oid, eid = observation["observation"]["id"], observation["experiment"]["id"]
    for job_id in ("old", "new"):
        workspace.add("job", {"id": job_id, "state": "succeeded"}, identifier=job_id)
        for row in measurements(oid):
            row |= {"job_id": job_id, "experiment_id": eid, "plot_revision": 0}
            workspace.add("trait_measurement", row)
    request = AnalysisRequest(kind="correlation", observation_ids=[oid], traits=["exg", "coverage"])
    params = prepare_analysis(workspace, request)
    assert params["measurement_job_ids"] == ["new"]
    params["_job_id"] = "analysis-test"
    payload = run_analysis(workspace.require(), params, lambda *_: None)
    view = AnalysisView.model_validate(payload["analysis"])
    assert len(view.measurement_ids) == 10
    assert len(payload["files"]) == 3
    for source, destination in payload["staged"].items():
        assert (workspace.require() / source).is_file()
        assert destination.startswith("results/analyses/analysis-test/")
    params["_snapshot"]["measurements"][0]["value"] = -100
    with pytest.raises(UserError, match="快照校验失败"):
        run_analysis(workspace.require(), params, lambda *_: None)
    workspace.update("observation", oid, {"plot_revision": 1})
    with pytest.raises(UserError, match="小区已修改"):
        prepare_analysis(workspace, request)
    historical = request.model_copy(update={"measurement_job_ids": ["old"]})
    assert prepare_analysis(workspace, historical)["measurement_job_ids"] == ["old"]


def test_report_contains_real_metrics_trace_and_readable_layout(tmp_path):
    request = AnalysisRequest(kind="regression", observation_ids=["o1"], target="coverage",
                              predictors=["exg"], method="linear")
    view = AnalysisView(
        id="analysis-1", kind="regression", title="覆盖度与ExG", job_id="analysis-job",
        request=request, result=calculate(request, measurements(), OBSERVATIONS),
        created_at="2025-03-01", measurement_job_ids=["measurement-job"],
        measurement_ids=[row["id"] for row in measurements()], snapshot_sha256="a" * 64,
        files=["results/analyses/analysis-job/analysis.json"],
    )
    params = {"request": ReportRequest(analysis_ids=[view.id]).model_dump(),
              "_analyses": [view.model_dump()], "_project": "2025盐城小麦实验",
              "_job_id": "报告作业"}
    payload = run_report(tmp_path, params, lambda *_: None)
    docx = tmp_path / next(source for source in payload["staged"] if source.endswith(".docx"))
    with zipfile.ZipFile(docx) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
        assert "覆盖度与ExG" in xml
        assert "measurement-job" in xml
        assert "样本内拟合结果" in xml
        assert "tblHeader" in xml and "cantSplit" in xml
        assert "D9D9D9" in xml
    evidence_path = tmp_path / next(source for source in payload["staged"] if source.endswith(".json"))
    evidence = json.loads(evidence_path.read_text("utf-8"))
    assert evidence["analyses"][0]["result"]["r2"] == pytest.approx(1)
