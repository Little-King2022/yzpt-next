from __future__ import annotations

from collections import defaultdict
from datetime import date
from statistics import fmean, stdev

from ..analysis.schemas import AnalysisRequest, TraitFilter
from ..core import UserError
from ..db import Workspace
from ..phenotyping.identity import measurement_identity, measurement_unit
from ..plot_dependencies import content_version
from ..workflow_models import DecisionRequest, PairingRequest, SelectionRequest
from .analysis import prepare_analysis
from .phenotyping import list_measurements
from .trial_design import save_version, stable_id, version_view
from .workflow_results import disposition, reviews


def statistics(rows: list[dict]) -> dict:
    by_plot = defaultdict(list)
    for row in rows:
        if row["included"]:
            by_plot[row["trial_plot_uid"] or row["plot_id"]].append(row["value"])
    values = [fmean(measurements) for measurements in by_plot.values()]
    replicates = {(row["block"], row["replicate"]) for row in rows
                  if row["included"] and row["replicate"]}
    return {"mean": fmean(values) if values else None, "sd": stdev(values) if len(values) > 1 else None,
            "n": len(values), "independent_replicates": len(replicates) if replicates else None,
            "missing": sum(row["value"] is None for row in rows),
            "excluded": sum(row["value"] is not None and not row["included"] for row in rows),
            "rows": rows}


def build_selection(workspace: Workspace, body: SelectionRequest) -> dict:
    with workspace.lock:
        traits = [rule.trait for rule in body.rules]
        if len(set(traits)) != len(traits) or (body.sort_trait and body.sort_trait not in traits):
            raise UserError("指标重复或排序指标未选中", "invalid_selection_rules")
        if any(rule.minimum is not None and rule.maximum is not None and rule.minimum > rule.maximum
               for rule in body.rules):
            raise UserError("下限不能大于上限", "invalid_selection_rules")
        filters = [TraitFilter(trait=rule.trait, minimum=rule.minimum, maximum=rule.maximum)
                   for rule in body.rules if rule.minimum is not None or rule.maximum is not None]
        kind = "screen" if filters else "distribution"
        request = AnalysisRequest(kind=kind, observation_ids=body.observation_ids,
            measurement_job_ids=body.measurement_job_ids, result_set_id=body.result_set_id,
            traits=traits if filters else traits[:1], filters=filters)
        snapshot = prepare_analysis(workspace, request, purpose="selection", trait_override=traits)["_snapshot"]
        scope = snapshot["scope"]
        by_stage = body.comparison_axis == "growth_stage"
        if by_stage and any(not row["growth_stage"] for row in snapshot["observations"]):
            raise UserError("选定观测缺少生育期记录", "growth_stage_required")
        if by_stage:
            scope["comparison_axis"] = "growth_stage_and_treatment"
        if body.unit != "material" and (body.material_ids or body.control_material_id):
            raise UserError("材料范围和材料对照须用于材料级鉴选", "selection_unit_mismatch")
        experiment_id = scope["experiment_id"]
        previous = workspace.get("selection_set", body.previous_id) if body.previous_id else None
        if previous and previous["parent_id"] != experiment_id:
            raise UserError("旧鉴选清单属于另一试验", "mixed_experiments")
        layout_id, assignment_id = scope["layout_version_id"], scope["assignment_version_id"]
        layout = workspace.get("trial_layout", layout_id)["data"] if layout_id else {}
        assignment = workspace.get("trial_assignment", assignment_id)["data"] if assignment_id else {}
        assignments = {row["trial_plot_uid"]: row for row in assignment.get("records", [])}
        materials = {row["material_id"] for row in assignments.values()}
        if set(body.material_ids) - materials or (body.control_material_id and body.control_material_id not in materials):
            raise UserError("选定材料缺少当前试验的有效分配", "assignment_required")
        observed = {row["id"]: row for row in snapshot["observations"]}
        measurements = {(row["observation_id"], row["plot_id"], row["analysis_trait"]): row
                        for row in snapshot["measurements"]}
        if len(measurements) != len(snapshot["measurements"]):
            raise UserError("同一小区指标包含多条测量，请建立成果集合", "duplicate_measurement")
        links = {(row["observation_id"], row["plot_id"]): row
                 for row in layout.get("links", []) if row["state"] == "matched"}
        groups: dict[tuple, dict] = {}
        for observation in snapshot["observations"]:
            observation_id = observation["id"]
            stratum = observation["growth_stage"] if by_stage else observation_id
            for feature in observation["selection_plots"]:
                plot_id, plot_code, version = feature["id"], feature["code"], feature["geometry_version"]
                link = links.get((observation_id, plot_id))
                trial_uid = link["trial_plot_uid"] if link and version == link["geometry_version"] else None
                if by_stage and not trial_uid:
                    raise UserError(f"小区“{plot_code}”缺少生育期汇总所需的跨期映射", "layout_required")
                mapped = assignments.get(trial_uid)
                if body.unit == "material" and not mapped:
                    raise UserError(f"小区“{plot_code}”缺少有效布局或材料分配", "assignment_required")
                mapped = mapped or {}
                treatment = mapped.get("treatment")
                entity = mapped["material_id"] if body.unit == "material" else trial_uid or plot_id
                entry_key = (stratum, entity, treatment)
                entry = groups.setdefault(entry_key, {
                    "id": stable_id(experiment_id, body.unit, body.comparison_axis, stratum, entity, treatment or ""),
                    "observation_id": observation_id, "date": observed[observation_id]["observed_at"],
                    "observation_ids": [], "stratum": stratum,
                    "growth_stage": observation["growth_stage"] if by_stage else None,
                    "entity_id": entity, "trial_plot_uid": trial_uid if body.unit == "plot" else None,
                    "label": (mapped.get("material_name") or mapped.get("raw", {}).get("material_id"))
                    if body.unit == "material" else plot_code,
                    "treatment": treatment, "roles": set(), "traits": defaultdict(list),
                })
                if observation_id not in entry["observation_ids"]:
                    entry["observation_ids"].append(observation_id)
                entry["roles"].add(mapped.get("entry_role") or "unknown")
                for trait in traits:
                    row = measurements.get((observation_id, plot_id, trait), {})
                    entry["traits"][trait].append({
                        "plot_id": plot_id, "plot_code": plot_code, "trial_plot_uid": trial_uid,
                        "observation_id": observation_id,
                        "replicate": mapped.get("replicate"), "block": mapped.get("block"),
                        "measurement_id": row.get("id"), "job_id": row.get("job_id"),
                        "value": row.get("value"), "included": row.get("analysis_included", False),
                        "reasons": row.get("exclusion_reasons", ["missing_measurement"]),
                    })
        units = {row["analysis_trait"]: row["unit"] for row in snapshot["measurements"]}
        for entry in groups.values():
            entry["roles"] = sorted(entry["roles"])
            entry["traits"] = {trait: statistics(rows) for trait, rows in entry["traits"].items()}
        control = defaultdict(list)
        for entry in groups.values():
            is_control = entry["roles"] == ["check"]
            if body.control_material_id:
                is_control = is_control and entry["entity_id"] == body.control_material_id
            if is_control:
                for trait, summary in entry["traits"].items():
                    if summary["mean"] is not None:
                        control[(entry["stratum"], entry["treatment"], trait)].append(entry)
        for entry in groups.values():
            reasons, missing = [], []
            for rule in body.rules:
                summary = entry["traits"][rule.trait]
                value = summary["mean"]
                checks = control[entry["stratum"], entry["treatment"], rule.trait]
                baseline = checks[0]["traits"][rule.trait]["mean"] if len(checks) == 1 else None
                delta = value - baseline if value is not None and baseline is not None else None
                summary.update({"control_id": checks[0]["id"] if len(checks) == 1 else None,
                                "control_mean": baseline, "control_delta": delta,
                                "control_relative": delta / baseline if delta is not None and baseline else None})
                if value is None:
                    missing.append({"trait": rule.trait, "code": "missing"})
                elif rule.minimum is not None and value < rule.minimum:
                    reasons.append({"trait": rule.trait, "code": "below_minimum"})
                elif rule.maximum is not None and value > rule.maximum:
                    reasons.append({"trait": rule.trait, "code": "above_maximum"})
            entry["decision"] = ("reject" if reasons or (missing and body.missing == "exclude")
                                 else "review" if missing else "candidate")
            entry["reasons"] = reasons + missing
        entries = sorted((entry for entry in groups.values() if (
            (not body.material_ids or entry["entity_id"] in body.material_ids)
            and (not body.treatments or entry["treatment"] in body.treatments)
        )), key=lambda entry: (entry["date"], entry["label"], entry["id"]))
        if body.sort_trait:
            rule = next(rule for rule in body.rules if rule.trait == body.sort_trait)
            if rule.direction == "range" and (rule.minimum is None or rule.maximum is None):
                raise UserError("按目标区间排序须填写上下限", "invalid_selection_rules")

            def sort_key(entry):
                value = entry["traits"][rule.trait]["mean"]
                if value is None:
                    return 1, 0
                if rule.direction == "range":
                    return 0, abs(value - (rule.minimum + rule.maximum) / 2)
                return 0, -value if rule.direction == "higher" else value

            entries.sort(key=sort_key)
        prior = {entry["id"]: entry["decision"] for entry in previous["data"]["entries"]} if previous else {}
        current = {entry["id"]: entry["decision"] for entry in entries}
        changes = {"added": sorted(current.keys() - prior.keys()), "removed": sorted(prior.keys() - current.keys()),
                   "changed": sorted(key for key in current.keys() & prior.keys() if current[key] != prior[key])}
        return save_version(workspace, "selection_set", experiment_id, {
            "name": body.title.strip() or "表型鉴选清单", "request": body.model_dump(),
            "scope": scope, "snapshot": snapshot, "snapshot_sha256": content_version(snapshot),
            "units": units, "entries": entries, "changes": changes,
            "labels": {row["analysis_trait"]: row["trait_label"] for row in snapshot["measurements"]},
            "standard_deviation": "sample_ddof_1", "comparison_axis": scope["comparison_axis"],
        })


def selection_revisions(workspace: Workspace, identifier: str) -> dict:
    revisions = sorted(workspace.list("selection_decision", identifier), key=lambda row: (
        row["created_at"], row["id"],
    ))
    return {row["data"]["entry_id"]: version_view(row) for row in revisions}


def save_decision(workspace: Workspace, identifier: str, request: DecisionRequest, actor: str) -> dict:
    with workspace.lock:
        selection = workspace.get("selection_set", identifier)
        entry = next((row for row in selection["data"]["entries"] if row["id"] == request.entry_id), None)
        if not entry:
            raise UserError("候选记录不存在", "selection_entry_missing", 404)
        reason = request.reason.strip()
        if not reason:
            raise UserError("须填写决定理由", "decision_reason_required")
        data = request.model_dump() | {"reason": reason, "actor": actor}
        current = selection_revisions(workspace, identifier).get(request.entry_id)
        if current and current["data"] == data:
            return current
        if (current["id"] if current else None) != request.previous_id:
            raise UserError("该鉴选决定已更新", "revision_conflict", 409)
        return save_version(workspace, "selection_decision", identifier, data)


def field_pairing(workspace: Workspace, request: PairingRequest) -> dict:
    with workspace.lock:
        book = workspace.get("field_book", request.field_book_id)
        results = workspace.get("phenotype_result_set", request.result_set_id)
        if book["parent_id"] != results["parent_id"]:
            raise UserError("实测表和成果集合须属于同一试验", "mixed_experiments")
        layout_id = book["data"]["layout_id"]
        if not layout_id:
            raise UserError("实测表没有小区布局版本", "layout_required")
        layout = workspace.get("trial_layout", layout_id)["data"]
        links = {row["plot_id"]: row for row in layout["links"] if row["state"] == "matched"}
        measurement_ids = set(results["data"]["measurement_ids"])
        rows = [row for job_id in results["data"]["job_ids"]
                for row in list_measurements(workspace, job_id=job_id)
                if row["id"] in measurement_ids and measurement_identity(row)["analysis_key"] == request.variable_id]
        if not rows:
            raise UserError("成果集合没有所选变量方法", "measurement_missing")
        field_values: dict[tuple, list] = defaultdict(list)
        excluded, pairs = [], []
        for record in book["data"]["records"]:
            if record["raw"]["variable_id"] != request.field_variable_id:
                continue
            if record["observation_unit_type"] != "plot" or record["value"] is None:
                excluded.append({"source_row": record["row"], "reason": "not_plot_or_missing"})
                continue
            field_values[record["trial_plot_uid"], record["observed_at"]].append(record)
        used_rows = set()
        review_map = reviews(workspace, "analysis")
        for row in rows:
            link = links.get(row["plot_id"])
            if not link or not disposition(row, review_map.get(row["id"]))["analysis_included"]:
                excluded.append({"measurement_id": row["id"], "reason": "unmatched_plot_or_qc"})
                continue
            observed = date.fromisoformat(row["observed_at"][:10])
            candidates = sorted((abs((date.fromisoformat(day) - observed).days), day, entries)
                                for (uid, day), entries in field_values.items() if uid == link["trial_plot_uid"])
            if not candidates or candidates[0][0] > request.tolerance_days or (
                len(candidates) > 1 and candidates[0][0] == candidates[1][0]
            ):
                excluded.append({"measurement_id": row["id"], "reason": "no_unique_date"})
                continue
            distance, day, entries = candidates[0]
            units = {record["unit"] for record in entries}
            methods = {(record["raw"]["method"], record.get("sample_level") or record["raw"]["sample_level"])
                       for record in entries}
            if units != {measurement_unit(row)} or len(methods) != 1:
                excluded.append({"measurement_id": row["id"], "reason": "incompatible_unit_or_method"})
                continue
            source_rows = [record["row"] for record in entries]
            used_rows.update(source_rows)
            actual = fmean(record["value"] for record in entries)
            pairs.append({"group": link["trial_plot_uid"], "measurement_id": row["id"],
                          "observation_id": row["observation_id"], "field_date": day, "days": distance,
                          "source_rows": source_rows, "actual": actual, "estimated": row["value"],
                          "error": row["value"] - actual, "unit": next(iter(units)), "method": sorted(methods)[0]})
        for entries in field_values.values():
            excluded.extend({"source_row": row["row"], "reason": "unpaired_field_sample"}
                            for row in entries if row["row"] not in used_rows)
        n = len(pairs)
        errors = [row["error"] for row in pairs]
        average = fmean(row["actual"] for row in pairs) if n else 0
        variance = sum((row["actual"] - average)**2 for row in pairs)
        return save_version(workspace, "field_pairing", book["parent_id"], {
            **request.model_dump(), "pairs": pairs, "excluded": excluded,
            "n": n, "independent_plots": len({row["group"] for row in pairs}),
            "bias": fmean(errors) if n else None, "mae": fmean(map(abs, errors)) if n else None,
            "rmse": fmean(value**2 for value in errors)**0.5 if n else None,
            "r2": 1 - sum(value**2 for value in errors) / variance if variance else None,
            "validation": "matched_sample_descriptive",
        })


def selection_page(workspace: Workspace, selection_id: str, offset: int = 0) -> dict:
    data = workspace.get("selection_set", selection_id)["data"]
    offset = max(offset, 0)
    entries = data["entries"][offset:offset + 8]
    revisions = selection_revisions(workspace, selection_id)
    return {"id": selection_id, "name": data["name"], "scope": data["scope"], "total": len(data["entries"]),
            "next_offset": offset + len(entries) if offset + len(entries) < len(data["entries"]) else None,
            "entries": [{key: entry[key] for key in (
                "id", "label", "date", "decision", "reasons", "observation_id", "treatment",
            )} | {"traits": {key: {k: v for k, v in stat.items() if k != "rows"}
                             for key, stat in entry["traits"].items()},
                   "revision": revisions.get(entry["id"])} for entry in entries]}
