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


def _selection_map(selections: list[dict]) -> dict:
    from rasterio.warp import transform_geom

    features = []
    for selection in selections:
        data = selection["data"]
        observations = {row["id"]: row for row in data["snapshot"]["observations"]}
        geometry = {(row["id"], plot["id"]): plot for row in observations.values()
                    for plot in row.get("selection_plots", [])}
        for entry in data["entries"]:
            values = {}
            for trait, summary in entry["traits"].items():
                for row in summary["rows"]:
                    values.setdefault((row.get("observation_id", entry["observation_id"]), row["plot_id"]), {})[trait] = {
                        key: row[key] for key in ("value", "measurement_id", "included", "reasons")
                    }
            revision = selection["decisions"].get(entry["id"], {})
            for (observation_id, plot_id), measurements in values.items():
                plot = geometry.get((observation_id, plot_id))
                if not plot:
                    continue
                features.append({"type": "Feature",
                    "geometry": transform_geom(observations[observation_id]["plot_crs"], "EPSG:4326",
                                               plot["geometry"]),
                    "properties": {
                        "selection_id": selection["id"], "entry_id": entry["id"], "label": entry["label"],
                        "plot_id": plot_id, "plot_code": plot["code"], "observation_id": observation_id,
                        "geometry_version": plot["geometry_version"], "date": observations[observation_id]["observed_at"],
                        "growth_stage": entry.get("growth_stage"),
                        "rule_decision": entry["decision"], "decision_revision": revision.get("id"),
                        "decision": revision.get("data", {}).get("decision", entry["decision"]),
                        "measurements": measurements,
                    }})
    return {"type": "FeatureCollection", "features": features}


def _selection_chart(path: Path, selections: list[dict]) -> None:
    from PIL import Image, ImageDraw, ImageFont

    counts = Counter()
    for selection in selections:
        for entry in selection["data"]["entries"]:
            decision = selection["decisions"].get(entry["id"], {}).get("data", {}).get("decision", entry["decision"])
            counts[decision] += 1
    categories = [("candidate", "#64748b"), ("keep", "#25846e"), ("reject", "#b4534b"), ("review", "#a46916")]
    image = Image.new("RGB", (940, 280), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=22)
    maximum = max(counts.values(), default=1)
    for index, (category, color) in enumerate(categories):
        y = 27 + index * 60
        length = round(640 * counts[category] / maximum)
        draw.text((15, y + 5), category, fill="#243243", font=font)
        if length:
            draw.rounded_rectangle((155, y, 155 + length, y + 37), radius=5, fill=color)
        draw.text((169 + length, y + 5), str(counts[category]), fill="#243243", font=font)
    image.save(path)


def run_report(root: Path, params: dict, progress) -> dict:
    from ..phenotyping import file_hash
    from ..plot_dependencies import content_version
    from .report import create_report

    request = ReportRequest.model_validate(params["request"])
    analyses = [AnalysisView.model_validate(row) for row in params["_analyses"]]
    job_id = params["_job_id"]
    base = f"reports/{job_id}"
    staging = inside(root, f"cache/{job_id}/report")
    staging.mkdir(parents=True, exist_ok=True)
    progress(0.15, "整理分析证据")
    selections = params.get("_selections", [])
    for item in selections:
        data = item["data"]
        if content_version(data["snapshot"]) != data["snapshot_sha256"]:
            raise UserError("鉴选快照校验失败", "snapshot_hash_mismatch")
    outputs = ["report.docx"]
    if selections:
        outputs.extend(["selection.csv", "plots.geojson", "decisions.png"])
        _write_json(staging / "plots.geojson", _selection_map(selections))
        _selection_chart(staging / "decisions.png", selections)
        with (staging / "selection.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["selection_id", "entry_id", "label", "observation_ids", "date", "growth_stage", "treatment",
                             "trait", "unit", "mean", "sd", "n", "independent_replicates", "missing",
                             "excluded", "control_delta", "control_relative", "rule_decision", "rule_reasons",
                             "decision", "decision_revision", "reason", "evidence"])
            for selection in selections:
                for entry in selection["data"]["entries"]:
                    revision = selection["decisions"].get(entry["id"], {})
                    decision = revision.get("data", {})
                    for trait, summary in entry["traits"].items():
                        writer.writerow(map(_safe_cell, [
                            selection["id"], entry["id"], entry["label"],
                            entry.get("observation_ids", [entry["observation_id"]]),
                            entry["date"], entry.get("growth_stage"), entry["treatment"], trait,
                            selection["data"]["units"].get(trait),
                            *[summary[key] for key in ("mean", "sd", "n", "independent_replicates", "missing",
                                                       "excluded", "control_delta", "control_relative")],
                            entry["decision"], entry["reasons"], decision.get("decision", entry["decision"]),
                            revision.get("id"), decision.get("reason"), summary["rows"],
                        ]))
    create_report(staging / "report.docx", request.title, params["_project"], analyses, selections,
                  selection_chart=staging / "decisions.png" if selections else None)
    _write_json(staging / "evidence.json", {
        "title": request.title, "project": params["_project"],
        "generated_at": now(), "analyses": [row.model_dump() for row in analyses],
        "selections": selections, "sha256": {name: file_hash(staging / name) for name in outputs},
    })
    outputs.append("evidence.json")
    view = ReportView(id=uid(), title=request.title, job_id=job_id,
                      analysis_ids=[row.id for row in analyses], created_at=now(),
                      selection_ids=[row["id"] for row in selections],
                      files=[f"{base}/{name}" for name in outputs])
    progress(0.95, "发布报告")
    return {
        "report": view.model_dump(), "files": view.files,
        "staged": {(staging / name).relative_to(root).as_posix(): f"{base}/{name}"
                   for name in outputs},
    }
