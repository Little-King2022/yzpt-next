from __future__ import annotations

import csv
from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from uuid import NAMESPACE_URL, uuid5

from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform

from ..core import UserError, inside
from ..db import Workspace
from ..phenotyping import file_hash
from ..plot_dependencies import content_version, geometry_version
from ..plots import Plots
from ..workflow_models import LayoutRequest, TableMapping

ENTRY_ROLES = {key: key for key in ("check", "test", "filler", "unknown")} | {
    "对照": "check", "参试": "test", "填充": "filler", "未知": "unknown",
}
SAMPLE_LEVELS = {"小区": "plot", "单株": "plant", "材料": "material"}


def stable_id(*parts: str) -> str:
    return uuid5(NAMESPACE_URL, content_version(parts)).hex


def version_view(row: dict) -> dict:
    return {key: row[key] for key in ("id", "created_at", "data")}


def latest(workspace: Workspace, kind: str, parent_id: str) -> dict | None:
    return max(workspace.list(kind, parent_id), key=lambda row: (row["created_at"], row["id"]),
               default=None)


def save_version(workspace: Workspace, kind: str, parent_id: str, data: dict) -> dict:
    identifier = stable_id(kind, parent_id, content_version(data))
    existing = next((row for row in workspace.list(kind, parent_id) if row["id"] == identifier), None)
    return version_view(existing or workspace.add(kind, data, parent_id, identifier))


def save_successor(workspace: Workspace, kind: str, parent_id: str,
                   data: dict, previous: dict | None) -> dict:
    if previous and {key: value for key, value in previous["data"].items()
                     if key != "previous_version_id"} == data:
        return version_view(previous)
    return save_version(workspace, kind, parent_id, data | {
        "previous_version_id": previous["id"] if previous else None,
    })


def trial_layout(workspace: Workspace, request: LayoutRequest, *, commit: bool = False) -> dict:
    with workspace.lock:
        workspace.get("experiment", request.experiment_id)
        scopes = sorted(set(request.observation_ids) | {request.reference_id})
        prior = latest(workspace, "trial_layout", request.experiment_id)
        plots = Plots(workspace)
        collections = {}
        for identifier in scopes:
            if workspace.get("observation", identifier)["parent_id"] != request.experiment_id:
                raise UserError("布局仅能关联同一试验的观测", "mixed_experiments")
            collections[identifier] = plots.collection(identifier)
        reference = collections[request.reference_id]
        if not reference["features"]:
            raise UserError("参考观测没有已保存的小区", "plots_required")
        old = prior["data"] if prior else {}
        assignment = latest(workspace, "trial_assignment", request.experiment_id)
        design_only = {row["raw"]["plot_code"]: row["trial_plot_uid"] for row in
                       (assignment or {}).get("data", {}).get("records", []) if row.get("design_only")}
        previous = {link["plot_id"]: link for link in old.get("links", []) if link["state"] == "matched"}
        registry = {item["uid"]: item for item in old.get("plots", [])}
        known_codes: dict[str, str] = {}
        reference_ids = {}
        reference_shapes = {}
        for feature in reference["features"]:
            identifier, properties = str(feature["id"]), feature["properties"]
            code = properties["plot_code"]
            override = request.links.get(identifier)
            uid = previous.get(identifier, {}).get("trial_plot_uid") or design_only.get(code) or stable_id(
                request.experiment_id, identifier)
            if override and override != "new":
                uid = override
            if override and override != "new" and uid not in registry:
                raise UserError("指定的试验小区不存在", "trial_plot_missing")
            if code in known_codes or uid in known_codes.values():
                raise UserError("参考观测的小区编码或映射重复", "duplicate_trial_plot")
            past = registry.get(uid, {})
            registry[uid] = {"uid": uid, "code": code, "field_code": properties.get("field_code"),
                             "code_history": list(dict.fromkeys([*past.get("code_history", []), code]))}
            known_codes[code] = uid
            reference_ids[identifier] = uid
            reference_shapes[uid] = shape(feature["geometry"])
        seen = set()
        links = [link for link in old.get("links", []) if link["observation_id"] not in scopes]
        for observation_id, collection in collections.items():
            project_geometry = Transformer.from_crs(collection["crs"], reference["crs"], always_xy=True)
            for feature in collection["features"]:
                identifier, properties = str(feature["id"]), feature["properties"]
                code = properties["plot_code"]
                seen.add(identifier)
                old_link = previous.get(identifier, {})
                source_plot = properties.get("_copied_from_plot")
                copied = reference_ids.get(source_plot) or previous.get(source_plot, {}).get("trial_plot_uid")
                override = request.links.get(identifier)
                if override == "new" and observation_id != request.reference_id:
                    uid = old_link.get("trial_plot_uid") or design_only.get(code) or stable_id(
                        request.experiment_id, identifier)
                    registry.setdefault(uid, {"uid": uid, "code": code,
                                              "field_code": properties.get("field_code"), "code_history": [code]})
                else:
                    uid = (reference_ids.get(identifier) or override or old_link.get("trial_plot_uid") or copied
                           or known_codes.get(code))
                if uid and uid not in registry:
                    raise UserError("指定的试验小区不存在", "trial_plot_missing")
                source = ("reference" if observation_id == request.reference_id else
                          "confirmed" if identifier in request.links else
                          old_link.get("source", "copied" if copied else "short_code"))
                state = "matched" if uid else "unmatched"
                reason = None
                if uid and source == "short_code":
                    boundary = transform(project_geometry.transform, shape(feature["geometry"]))
                    intersection = boundary.intersection(reference_shapes[uid]).area if uid in reference_shapes else 0
                    if properties.get("field_code") != registry[uid]["field_code"]:
                        reason = "field_mismatch"
                    elif intersection <= 0:
                        reason = "nonoverlapping_boundary"
                    if reason:
                        state = "conflict"
                links.append({"observation_id": observation_id, "plot_id": identifier,
                              "code": code, "trial_plot_uid": uid, "state": state, "source": source,
                              "reason": reason,
                              "geometry_version": geometry_version(feature["geometry"], collection["crs"])})
        if set(request.links) - seen:
            raise UserError("指定映射包含范围外的小区", "invalid_plot_selection")
        counts = Counter((row["observation_id"], row["trial_plot_uid"]) for row in links)
        for link in links:
            if link["trial_plot_uid"] and counts[(link["observation_id"], link["trial_plot_uid"])] > 1:
                link["state"] = "conflict"
                link["reason"] = "duplicate_mapping"
        data = {"experiment_id": request.experiment_id, "reference_id": request.reference_id,
                "reference_crs": reference["crs"], "links": sorted(links, key=lambda link: (
                    link["observation_id"], link["code"], link["plot_id"],
                )),
                "plots": sorted(registry.values(), key=lambda row: (row["code"], row["uid"])),
                "counts": {"trial_plots": len({link["trial_plot_uid"] for link in links
                                              if link["state"] == "matched"}),
                           "observation_plots": len(links),
                           "unresolved": sum(link["state"] != "matched" for link in links)}}
        assert_token(request.token, content_version(data), commit)
        if commit:
            return save_successor(workspace, "trial_layout", request.experiment_id, data, prior)
        return data | {"token": content_version(data)}


def assert_token(expected: str | None, current: str, commit: bool) -> None:
    if commit and expected != current:
        raise UserError("预览已失效，请重新检查后保存", "revision_conflict", 409)


def source_table(workspace: Workspace, request: TableMapping) -> tuple[dict, list[dict]]:
    dataset = workspace.get("dataset", request.dataset_id)
    observation = workspace.get("observation", dataset["parent_id"])
    data = dataset["data"]
    if observation["parent_id"] != request.experiment_id or data.get("kind") != "table":
        raise UserError("请选择试验内已导入的表格", "invalid_table")
    original = inside(workspace.require(), data["path_rel"])
    path = inside(workspace.require(), data.get("meta", {}).get("preview_rel", data["path_rel"]))
    if not original.is_file() or not path.is_file():
        raise UserError("表格源文件已不可用", "source_missing", 404)
    digest = file_hash(original)
    try:
        with path.open(encoding="utf-8-sig" if path != original else request.encoding, newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t" if data["format"] == "tsv" else ",")
            columns = reader.fieldnames or []
            if len(set(columns)) != len(columns) or set(request.columns.values()) - set(columns):
                raise UserError("表头重复或映射列不存在", "invalid_table_columns")
            rows = []
            start_line = 2
            for index, row in enumerate(reader, start=2):
                if index > 50001:
                    raise UserError("单次最多读取五万行", "table_too_large")
                rows.append({"row": start_line, "values": {key: (row[column] or "").strip()
                             for key, column in request.columns.items()},
                             "malformed": None in row or any(value is None for value in row.values())})
                start_line = reader.line_num + 1
    except (UnicodeError, csv.Error) as error:
        raise UserError("表格编码或内容无效", "invalid_table_encoding") from error
    if digest != file_hash(original):
        raise UserError("读取期间表格已变化", "revision_conflict", 409)
    return {"dataset_id": dataset["id"], "sha256": digest, "path_rel": data["path_rel"],
            "columns": request.columns, "encoding": request.encoding}, rows


def map_trial_table(workspace: Workspace, request: TableMapping, kind: str, *, commit: bool = False) -> dict:
    with workspace.lock:
        layout = latest(workspace, "trial_layout", request.experiment_id)
        assignment = latest(workspace, "trial_assignment", request.experiment_id)
        codes = defaultdict(list)
        if layout:
            active = {link["trial_plot_uid"] for link in layout["data"]["links"] if link["state"] == "matched"}
            for plot in layout["data"]["plots"]:
                if plot["uid"] in active:
                    codes[plot["code"]].append(plot)
        source, rows = source_table(workspace, request)
        if kind == "trial_assignment":
            # Materials with identical names remain distinct unless their explicit numbers agree.
            required = {"plot_code", "material_id"}
        else:
            required = {"observed_at", "variable_id", "value", "unit", "sample_level", "method"}
        if required - request.columns.keys():
            raise UserError("未映射必要表头：" + "、".join(sorted(required - request.columns.keys())),
                            "missing_table_columns")
        material_names: dict[str, set] = defaultdict(set)
        known_materials = {item["material_id"] for item in (assignment or {}).get("data", {}).get("records", [])}
        workspace_id = workspace.binding()["workspace_id"]
        records = []
        for row in rows:
            values = row["values"]
            issues = ["malformed_row"] if row["malformed"] else []
            matches = codes[values.get("plot_code", "")]
            trial_plot = matches[0] if len(matches) == 1 else None
            design_only = kind == "trial_assignment" and not layout and bool(values.get("plot_code"))
            if (kind == "trial_assignment" or values.get("plot_code")) and not (trial_plot or design_only):
                issues.append("ambiguous_plot" if matches else "unknown_plot")
            if trial_plot and values.get("field_code") and values["field_code"] != trial_plot["field_code"]:
                issues.append("field_mismatch")
            external_id = values.get("material_id")
            material = stable_id(workspace_id, external_id) if external_id else None
            trial_plot_uid = trial_plot["uid"] if trial_plot else None
            if design_only:
                trial_plot_uid = stable_id("design_plot", request.experiment_id, values["plot_code"])
            record = {"row": row["row"], "raw": values, "material_id": material,
                      "trial_plot_uid": trial_plot_uid, "design_only": design_only, "issues": issues}
            if kind == "trial_assignment":
                if not material:
                    issues.append("material_required")
                if values.get("entry_role") and values["entry_role"] not in ENTRY_ROLES:
                    issues.append("invalid_entry_role")
                if material and values.get("material_name"):
                    material_names[material].add(values["material_name"])
                record |= {key: values.get(key) or None for key in (
                    "material_name", "replicate", "block", "treatment", "col",
                )} | {"design_row": values.get("row") or None,
                      "entry_role": ENTRY_ROLES.get(values.get("entry_role"))}
            else:
                normalize_field_observation(record)
                if material and material not in known_materials:
                    issues.append("unknown_material")
            records.append(record)
        keys = [record["trial_plot_uid"] if kind == "trial_assignment" else (
            record["trial_plot_uid"], record["material_id"], record.get("observed_at"),
            record["raw"].get("variable_id"), record["raw"].get("method"),
            record.get("sample_level"), record["raw"].get("sample_id"),
        ) for record in records]
        counts = Counter(keys)
        for record, key in zip(records, keys, strict=True):
            if key is not None and counts[key] > 1:
                record["issues"].append("duplicate_row")
        data = {"experiment_id": request.experiment_id, "layout_id": layout["id"] if layout else None,
                "source": source, "records": records,
                "materials": {key: sorted(names) for key, names in material_names.items()}}
        token = content_version(data)
        blocked = sum(bool(record["issues"]) for record in records)
        assert_token(request.token, token, commit)
        if commit:
            if not records or blocked:
                raise UserError("表格有待处理的行，保存前须修正", "table_rows_blocked")
            if kind == "trial_assignment":
                return save_successor(workspace, kind, request.experiment_id, data, assignment)
            return save_version(workspace, kind, request.experiment_id, data)
        return data | {"token": token, "blocked": blocked}


def normalize_field_observation(record: dict) -> None:
    values, issues = record["raw"], record["issues"]
    try:
        observed = datetime.fromisoformat(values["observed_at"].replace("/", "-")).date().isoformat()
    except ValueError:
        observed = None
        issues.append("invalid_date")
    if not values["variable_id"] or not values["method"]:
        issues.append("missing_method_or_variable")
    if not record["trial_plot_uid"] and not record["material_id"]:
        issues.append("observation_unit_required")
    level = SAMPLE_LEVELS.get(values["sample_level"], values["sample_level"])
    sample_levels = {"plot", "plant", "material"} if record["trial_plot_uid"] else {"material"}
    if level not in sample_levels or (record["trial_plot_uid"] and level == "material"):
        issues.append("sample_level_mismatch")
    if level == "plant" and not values.get("sample_id"):
        issues.append("sample_id_required")
    value = None
    if values["value"] not in {"", "NA", "N/A"}:
        try:
            value = float(values["value"])
            if not isfinite(value):
                raise ValueError
        except ValueError:
            value = None
            issues.append("invalid_value")
    unit = values["unit"]
    conversions = {"mm": ("m", 0.001), "cm": ("m", 0.01), "m": ("m", 1.0),
                   "%": ("%", 1.0), "1": ("1", 1.0), "count": ("count", 1.0),
                   "g": ("kg", 0.001), "kg": ("kg", 1.0)}
    if unit not in conversions:
        issues.append("unknown_unit")
    canonical, scale = conversions.get(unit, (None, 1.0))
    record |= {"observed_at": observed, "unit": canonical, "conversion_factor": scale, "sample_level": level,
               "observation_unit_type": "plot" if record["trial_plot_uid"] else "material",
               "value": None if value is None else value * scale}
