from __future__ import annotations

import csv
import hashlib
import json
import math
from itertools import islice
from pathlib import Path

import geopandas as gpd
from pyproj import CRS, Transformer
from shapely.geometry import shape

from ..core import UserError, inside
from ..phenotyping import file_hash, signature


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def numeric(value) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def file_rows(path: Path) -> list[dict]:
    if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise UserError("样本文件不存在或超过 32 MB", "invalid_sample_file")
    try:
        if path.suffix.lower() == ".xlsx":
            from openpyxl import load_workbook

            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                iterator = workbook.active.iter_rows(values_only=True)
                headers = [str(value) for value in next(iterator)]
                rows = []
                for row in iterator:
                    rows.append(dict(zip(headers, row, strict=False)))
                    if len(rows) > 100000:
                        raise UserError("样本数量超过 100000 条", "sample_too_large")
                return rows
            finally:
                workbook.close()
        if path.suffix.lower() not in {".csv", ".tsv"}:
            raise UserError("样本表格须为 CSV、TSV 或 XLSX", "unsupported_sample_file")
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise UserError("样本表格字段为空或重复", "invalid_sample_fields")
            rows = list(islice(reader, 100001))
            if len(rows) > 100000:
                raise UserError("样本数量超过 100000 条", "sample_too_large")
            return rows
    except UserError:
        raise
    except (ValueError, OSError, UnicodeError, StopIteration) as error:
        raise UserError("无法读取样本表格", "invalid_sample_file") from error


def freeze_samples(workspace, plots, body) -> dict:
    source = body.samples
    if source is None:
        return {"rows": [], "excluded": [], "source": {}, "response_name": "", "unit": ""}
    rows, excluded = [], []
    metadata = {"kind": source.kind}
    response_name, unit = source.response_field, body.response_unit
    if source.kind == "measurement":
        observation = workspace.get("observation", body.observation_id)
        collection = plots.collection(body.observation_id)
        features = {str(feature["id"]): feature for feature in collection["features"]}
        measurements = [item for item in workspace.list("trait_measurement", body.observation_id)
                        if item["data"]["trait"] == source.trait]
        if not measurements:
            raise UserError("当前观测没有响应指标测量", "response_measurement_missing")
        selected_job = source.measurement_job_id or max(measurements,
            key=lambda item: (item["created_at"], item["data"]["job_id"]))["data"]["job_id"]
        measurements = [item for item in measurements if item["data"]["job_id"] == selected_job]
        if not measurements:
            raise UserError("所选解析作业没有该响应指标", "response_measurement_missing")
        metadata |= {"measurement_job_id": selected_job, "plot_revision": collection["revision"],
            "observation_revision": observation["updated_at"], "trait": source.trait,
            "measurements": [item["data"] for item in measurements]}
        units = {item["data"].get("unit", "") for item in measurements}
        if len(units) != 1:
            raise UserError("响应指标的单位不一致", "response_unit_mismatch")
        actual_unit = next(iter(units))
        if unit and unit != actual_unit:
            raise UserError("响应单位与测量结果不一致", "response_unit_mismatch")
        unit = actual_unit or "1"
        response_name = measurements[0]["data"].get("trait_label", source.trait)
        for item in measurements:
            measurement = item["data"]
            feature = features.get(measurement["plot_id"])
            if not feature or measurement["plot_revision"] != collection["revision"]:
                raise UserError("响应测量的小区版本已变化，请重新解析", "stale_measurements", 409)
            expected = measurement.get("geometry_sha256")
            if expected and expected != hashlib.sha256(json.dumps(feature["geometry"],
                    sort_keys=True).encode()).hexdigest():
                raise UserError("响应测量与当前小区几何不一致", "stale_measurements", 409)
            value = numeric(measurement.get("value"))
            blocking = set(measurement.get("qc", [])) - {"agricultural_accuracy_unverified",
                                                         "custom_formula_unvalidated"}
            if value is None or blocking:
                excluded.append({"id": item["id"], "reason": "response_missing_or_qc"})
                continue
            geometry = shape(feature["geometry"])
            center = geometry.centroid
            properties = feature.get("properties", {})
            group = (str(properties.get(source.group_field, "")) if source.group_field and body.grouping == "source"
                     else measurement["experiment_id"] + ":" + measurement["plot_code"])
            rows.append({"id": item["id"], "plot_code": measurement["plot_code"], "x": center.x,
                "y": center.y, "crs": collection["crs"], "response": value,
                "geometry": feature["geometry"], "group": group,
                "split": properties.get(source.split_field) if source.split_field else None})
    else:
        if source.kind == "csv":
            path = Path(source.csv_path).expanduser()
            if not path.is_absolute() or path.suffix.lower() != ".csv":
                raise UserError("请选择绝对路径的 CSV 样本", "invalid_sample_file")
            path = path.resolve()
            metadata |= {"path": str(path)}
        else:
            dataset = workspace.get("dataset", source.dataset_id)
            if dataset["data"].get("kind") != source.kind:
                raise UserError("样本数据集类型不匹配", "invalid_sample_source")
            path = inside(workspace.require(), dataset["data"]["path_rel"])
            metadata |= {"dataset_id": dataset["id"], "dataset_revision": dataset["updated_at"],
                         "path": str(path)}
        if not path.is_file():
            raise UserError("样本文件不存在", "invalid_sample_file")
        initial_signature = signature(path)
        if source.kind == "vector":
            fields = list(dict.fromkeys(value for value in [source.response_field,
                source.group_field, source.split_field] if value))
            frame = gpd.read_file(path, rows=100001, columns=fields)
            if frame.crs is None:
                raise UserError("样本矢量缺少坐标系", "sample_crs_missing")
            if len(frame) > 100000:
                raise UserError("样本数量超过 100000 条", "sample_too_large")
            crs = frame.crs.to_string()
            records = []
            for index, row in frame.iterrows():
                geometry = row.geometry
                if geometry is None or geometry.is_empty or geometry.geom_type != "Point":
                    raise UserError("矢量回归样本须为点要素", "sample_geometry_invalid")
                records.append(dict(row.drop(labels=[frame.geometry.name])) |
                    {"_x": geometry.x, "_y": geometry.y, "_id": str(index)})
        else:
            records = file_rows(path)
            try:
                crs = CRS.from_user_input(source.crs).to_string()
            except Exception as error:
                raise UserError("样本坐标系无效", "sample_crs_invalid") from error
        for index, record in enumerate(records):
            identifier = str(record.get("_id", index + 1))
            if source.response_field not in record:
                raise UserError("样本缺少响应值字段", "sample_field_missing")
            if source.group_field and source.group_field not in record:
                raise UserError("样本缺少分组字段", "sample_field_missing")
            if source.split_field and source.split_field not in record:
                raise UserError("样本缺少划分字段", "sample_field_missing")
            x = numeric(record.get("_x" if source.kind == "vector" else source.x_field))
            y = numeric(record.get("_y" if source.kind == "vector" else source.y_field))
            value = numeric(record.get(source.response_field))
            if x is None or y is None or value is None:
                excluded.append({"id": identifier, "reason": "coordinate_or_response_missing"})
                continue
            rows.append({"id": identifier, "plot_code": str(record.get("plot_code", "")),
                "x": x, "y": y, "crs": crs, "response": value, "geometry": None,
                "group": str(record.get(source.group_field, "")) if source.group_field else "",
                "split": str(record.get(source.split_field, "")) if source.split_field else None})
        if signature(path) != initial_signature:
            raise UserError("样本文件在读取期间发生变化", "sample_changed", 409)
        metadata |= {"file_signature": initial_signature,
                     "sha256": file_hash(path)}
        if signature(path) != initial_signature:
            raise UserError("样本文件在校验期间发生变化", "sample_changed", 409)
        if not unit:
            raise UserError("点样本须声明响应值单位", "response_unit_required")
    if not rows:
        raise UserError("样本没有有效坐标和响应值", "valid_samples_required")
    seen = set()
    experiment_id = workspace.get("observation", body.observation_id)["parent_id"]
    for row in rows:
        if source.kind != "measurement" and body.grouping == "plot" and row["group"]:
            if not row["group"].startswith(experiment_id + ":"):
                row["group"] = experiment_id + ":" + row["group"]
        transformer = Transformer.from_crs(row["crs"], "EPSG:4326", always_xy=True)
        longitude, latitude = transformer.transform(row["x"], row["y"], errcheck=True)
        if not (math.isfinite(longitude) and math.isfinite(latitude) and
                -180 <= longitude <= 180 and -90 <= latitude <= 90):
            raise UserError("样本坐标超出有效范围", "sample_coordinate_invalid")
        coordinate = (round(longitude, 10), round(latitude, 10))
        if coordinate in seen:
            raise UserError("样本包含重复位置，不能重复计入训练或验证", "duplicate_samples")
        seen.add(coordinate)
        row |= {"longitude": longitude, "latitude": latitude}
    return {"rows": rows, "excluded": excluded, "source": metadata,
            "response_name": response_name, "unit": unit}
