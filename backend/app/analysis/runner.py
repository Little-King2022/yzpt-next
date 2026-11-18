from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

from ..core import UserError, inside, now, uid
from .schemas import AnalysisRequest, AnalysisView, ReportRequest, ReportView
from .statistics import analysis_trait, calculate


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), "utf-8")


def _csv_rows(kind: str, result: dict) -> tuple[list[str], list[list]]:
    if kind == "correlation":
        fields = ["x", "y", "r", "p", "n"]
        return fields, [[row.get(key) for key in fields] for row in result["cells"]]
    if kind == "regression":
        fields = ["plot_id", "plot_code", "observation_id", "x", "actual", "predicted", "residual"]
        return fields, [[row.get(key) for key in fields] for row in result["points"]]
    if kind == "trend":
        fields = ["observation_id", "date", "group", "mean", "std", "n"]
        return fields, [[row.get(key) for key in fields] for row in result["trend_points"]]
    if kind == "distribution":
        fields = ["label", "count", "mean", "std", "minimum", "maximum"]
        return fields, [[row.get(key) for key in fields] for row in result["groups"]]
    if kind == "screen":
        traits = result["traits"]
        fields = ["plot_id", "plot_code", "observation_id", *traits]
        return fields, [[row["plot_id"], row["plot_code"], row["observation_id"],
                         *[row["values"].get(trait) for trait in traits]] for row in result["selected"]]
    fields = ["factor", "q", "n", "strata_count", "boundaries"]
    return fields, [[row.get(key) for key in fields] for row in result["factors"]]


def _safe_cell(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def _trait_labels(rows: list[dict]) -> dict[str, str]:
    definitions = {analysis_trait(row): row for row in rows}
    labels = {key: row.get("trait_label") or row["trait"] for key, row in definitions.items()}
    counts = Counter(labels.values())
    for key, row in definitions.items():
        if counts[labels[key]] < 2:
            continue
        formula = row.get("params", {}).get("expression") if row["trait"] == "band_math" else ""
        signature = row.get("method_signature") or key
        detail = " · ".join(part for part in (formula, signature[:8]) if part)
        labels[key] = f"{labels[key]} · {detail}"
    return labels


def run_analysis(root: Path, params: dict, progress) -> dict:
    from ..services.analysis import TITLES, _digest

    request = AnalysisRequest.model_validate(params["request"])
    snapshot = params["_snapshot"]
    if _digest(snapshot) != params["snapshot_sha256"]:
        raise UserError("测量快照校验失败", "snapshot_hash_mismatch")
    job_id = params["_job_id"]
    progress(0.1, "读取测量快照")
    result = calculate(request, snapshot["measurements"], snapshot["observations"])
    result.trait_labels = _trait_labels(snapshot["measurements"])
    progress(0.65, "保存统计结果")
    base = f"results/analyses/{job_id}"
    staging = inside(root, f"cache/{job_id}/analysis")
    staging.mkdir(parents=True, exist_ok=True)
    files = [f"{base}/analysis.json", f"{base}/values.csv", f"{base}/inputs.json"]
    view = AnalysisView(
        id=uid(), kind=request.kind, title=request.title or TITLES[request.kind], job_id=job_id,
        request=request, result=result, created_at=now(),
        measurement_job_ids=params["measurement_job_ids"],
        measurement_ids=[row["id"] for row in snapshot["measurements"]],
        observations=snapshot["observations"],
        snapshot_sha256=params["snapshot_sha256"], files=files,
    )
    _write_json(staging / "analysis.json", view.model_dump())
    _write_json(staging / "inputs.json", snapshot)
    fields, values = _csv_rows(request.kind, result.model_dump())
    with (staging / "values.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        writer.writerows([_safe_cell(value) for value in row] for row in values)
    progress(0.95, "发布分析成果")
    return {
        "analysis": view.model_dump(), "files": files,
        "staged": {(staging / name).relative_to(root).as_posix(): f"{base}/{name}"
                   for name in ("analysis.json", "values.csv", "inputs.json")},
    }


def run_report(root: Path, params: dict, progress) -> dict:
    from .report import create_report

    request = ReportRequest.model_validate(params["request"])
    analyses = [AnalysisView.model_validate(row) for row in params["_analyses"]]
    job_id = params["_job_id"]
    base = f"reports/{job_id}"
    staging = inside(root, f"cache/{job_id}/report")
    staging.mkdir(parents=True, exist_ok=True)
    progress(0.15, "整理分析证据")
    create_report(staging / "report.docx", request.title, params["_project"], analyses)
    _write_json(staging / "evidence.json", {
        "title": request.title, "project": params["_project"],
        "generated_at": now(), "analyses": [row.model_dump() for row in analyses],
    })
    view = ReportView(id=uid(), title=request.title, job_id=job_id,
                      analysis_ids=[row.id for row in analyses], created_at=now(),
                      files=[f"{base}/report.docx", f"{base}/evidence.json"])
    progress(0.95, "发布报告")
    return {
        "report": view.model_dump(), "files": view.files,
        "staged": {(staging / name).relative_to(root).as_posix(): f"{base}/{name}"
                   for name in ("report.docx", "evidence.json")},
    }
