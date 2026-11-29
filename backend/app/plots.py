from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from pyproj import CRS, Geod, Transformer
from shapely import STRtree
from shapely.geometry import mapping, shape
from shapely.ops import transform
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .core import UserError, now, uid
from .db import Entity, Plot, RunEvent, Workspace
from .schemas import PlotSave, TemplateInput
from .services.observations import saved_plot_counts
from .services.presentation import preview_dataset


def valid_crs(value: str) -> CRS:
    try:
        return CRS.from_user_input(value)
    except Exception as error:
        raise UserError("坐标参考系无效", "invalid_crs") from error


def area_m2(geom, crs: CRS) -> float:
    if crs.is_projected:
        return float(geom.area * crs.axis_info[0].unit_conversion_factor ** 2)
    return abs(float(Geod(ellps="WGS84").geometry_area_perimeter(geom)[0]))


def code_for(region: str, experiment: str, field: str, sequence: int) -> str:
    if not 1 <= sequence <= 999:
        raise UserError("单个田块的小区序号应为 1–999", "plot_sequence_limit")
    return f"{region}{experiment}{field}P{sequence:03d}"


def template(data: TemplateInput) -> dict:
    crs = valid_crs(data.crs)
    if not crs.is_projected or not math.isclose(crs.axis_info[0].unit_conversion_factor, 1):
        raise UserError("模板须使用米制投影坐标系", "metric_crs_required")
    if data.rows * data.columns > 999:
        raise UserError("单个田块最多生成 999 个小区", "plot_sequence_limit")
    angle = math.radians(data.angle)

    def point(x: float, y: float) -> list[float]:
        return [
            data.origin_x + x * math.cos(angle) - y * math.sin(angle),
            data.origin_y + x * math.sin(angle) + y * math.cos(angle),
        ]

    features = []
    for row in range(data.rows):
        for column in range(data.columns):
            x, y = column * (data.width + data.gap_x), row * (data.height + data.gap_y)
            ring = [
                point(x, y),
                point(x + data.width, y),
                point(x + data.width, y + data.height),
                point(x, y + data.height),
                point(x, y),
            ]
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Polygon", "coordinates": [ring]},
                    "properties": {"source": "template", "name": f"{row + 1}-{column + 1}"},
                }
            )
    return {"type": "FeatureCollection", "features": features, "crs": data.crs, "revision": 0}


class Plots:
    def __init__(self, workspace: Workspace):
        self.ws = workspace

    def stats(self) -> list[dict]:
        counts = saved_plot_counts(self.ws)
        datasets = defaultdict(list)
        for item in self.ws.list("dataset"):
            datasets[item["parent_id"]].append(item)
        result = []
        for observation in self.ws.list("observation"):
            items = datasets.get(observation["id"], [])
            kinds = [item["data"].get("kind") for item in items]
            thumbnail = preview_dataset(items)
            result.append(
                {
                    "observation_id": observation["id"],
                    "plots": counts.get(observation["id"], 0),
                    "plot_crops": sum(
                        len(item["data"].get("meta", {}).get("items", []))
                        for item in items
                        if item["data"].get("kind") == "plot_crop"
                    ),
                    "rasters": kinds.count("raster"),
                    "tables": kinds.count("table"),
                    "pointclouds": kinds.count("pointcloud"),
                    "thumbnail_dataset_id": thumbnail,
                }
            )
        return result

    def revision(self, observation_id: str) -> int:
        return int(self.ws.get("observation", observation_id)["data"].get("plot_revision", 0))

    def collection(self, observation_id: str) -> dict:
        with self.ws.session() as session:
            observation = session.get(Entity, observation_id)
            if observation is None or observation.kind != "observation" or observation.deleted_at:
                raise UserError("记录不存在或已删除", "not_found", 404)
            rows = list(
                session.scalars(
                    select(Plot)
                    .where(Plot.observation_id == observation_id)
                    .order_by(Plot.plot_code)
                )
            )
            crs = rows[0].crs if rows else "EPSG:3857"
            features = []
            transformers: dict[str, Transformer] = {}
            for row in rows:
                geom = row.geom
                if row.crs != crs:
                    if row.crs not in transformers:
                        transformers[row.crs] = Transformer.from_crs(row.crs, crs, always_xy=True)
                    geom = mapping(transform(transformers[row.crs].transform, shape(geom)))
                features.append(
                    {
                        "type": "Feature",
                        "id": row.id,
                        "geometry": geom,
                        "properties": row.data
                        | {
                            "plot_code": row.plot_code,
                            "plot_seq": row.plot_seq,
                            "field_id": row.field_id,
                        },
                    }
                )
            return {
                "type": "FeatureCollection",
                "features": features,
                "crs": crs,
                "revision": int(observation.data.get("plot_revision", 0)),
            }

    def save(
        self, request: PlotSave, *, on_saved: Callable[[Session, int], None] | None = None,
        actor: str = "human", run_id: str | None = None,
    ) -> dict:
        with self.ws.session() as session:
            observation = self.ws.get("observation", request.observation_id)
            if self.revision(request.observation_id) != request.revision:
                raise UserError("小区已被其他编辑更新，请重新载入", "revision_conflict", 409)
            experiment = self.ws.get("experiment", observation["parent_id"])
            project = self.ws.list("project")[0]
            default_field = self.ws.get("field", request.field_id)
            if default_field["parent_id"] != request.observation_id:
                raise UserError("田块不属于当前观测", "field_mismatch")
            crs = valid_crs(request.crs)
            to_wgs84 = Transformer.from_crs(crs, 4326, always_xy=True)
            existing = {
                row.id: row
                for row in session.scalars(
                    select(Plot).where(Plot.observation_id == request.observation_id)
                )
            }
            if request.recode.keys() - existing.keys():
                raise UserError("编码调整包含其他观测的小区", "plot_id_mismatch")
            geometries = []
            prepared: list[dict[str, Any]] = []
            used_ids: set[str] = set()
            used_codes: set[str] = set()
            sequences: dict[str, int] = {}
            definitions = [row["data"] for row in self.ws.list("plot_field_def")]
            fields_by_id = {
                field["id"]: field for field in self.ws.list("field", request.observation_id)
            }
            for row in existing.values():
                sequences[row.field_id] = max(sequences.get(row.field_id, 0), row.plot_seq)
            for feature in request.features:
                try:
                    geom = shape(feature.geometry.model_dump())
                except (ValueError, TypeError, IndexError) as error:
                    raise UserError("小区几何无效，请检查边界", "invalid_geometry") from error
                if (
                    geom.is_empty
                    or not geom.is_valid
                    or not all(math.isfinite(v) for v in geom.bounds)
                ):
                    raise UserError("小区几何无效，请检查边界", "invalid_geometry")
                area = area_m2(geom, crs)
                if area < 0.01:
                    raise UserError("小区面积小于 0.01 平方米", "small_plot")
                old = existing.get(feature.id or "")
                if feature.id and old is None:
                    raise UserError("小区编号不属于当前观测", "plot_id_mismatch")
                identifier = old.id if old else uid()
                if identifier in used_ids:
                    raise UserError("小区编号重复", "duplicate_plot_id")
                used_ids.add(identifier)
                field_id = (
                    old.field_id if old else feature.properties.get("field_id", request.field_id)
                )
                if field_id in (None, ""):
                    field_id = request.field_id
                field = fields_by_id.get(field_id)
                if field is None:
                    raise UserError("田块不属于当前观测", "field_mismatch")
                if old:
                    sequence, code = old.plot_seq, old.plot_code
                    if identifier in request.recode:
                        sequence = request.recode[identifier]
                        code = code_for(old.data.get("region_code", project["data"]["region_code"]),
                                        old.data.get("experiment_code", experiment["code"]),
                                        field["code"], sequence)
                        sequences[field_id] = max(sequences.get(field_id, 0), sequence)
                else:
                    imported = feature.properties
                    same_scope = (
                        imported.get("region_code") == project["data"]["region_code"]
                        and imported.get("experiment_code") == experiment["code"]
                        and imported.get("field_code") == field["code"]
                    )
                    imported_sequence = imported.get("plot_seq")
                    preserve_sequence = (
                        same_scope
                        and isinstance(imported_sequence, (int, float))
                        and math.isfinite(imported_sequence)
                        and imported_sequence == int(imported_sequence)
                    )
                    sequence = (
                        int(imported_sequence)
                        if preserve_sequence
                        else sequences.get(field_id, 0) + 1
                    )
                    sequences[field_id] = max(sequences.get(field_id, 0), sequence)
                    code = code_for(
                        project["data"]["region_code"], experiment["code"], field["code"], sequence
                    )
                    if same_scope and imported.get("plot_code") and code != imported["plot_code"]:
                        raise UserError("导入小区编码与分段字段不一致", "invalid_import_code")
                if code in used_codes:
                    raise UserError("小区编码重复", "duplicate_plot_code")
                used_codes.add(code)
                geographic = transform(to_wgs84.transform, geom)
                if not all(math.isfinite(v) for v in geographic.bounds):
                    raise UserError("小区坐标超出坐标系范围", "invalid_coordinates")
                props = {
                    k: v
                    for k, v in feature.properties.items()
                    if k
                    not in {
                        "plot_code",
                        "plot_seq",
                        "field_id",
                        "area_m2",
                        "bbox",
                        "centroid_lon",
                        "centroid_lat",
                        "_copied_from_plot",
                    }
                }
                if old and "_copied_from_plot" in old.data:
                    props["_copied_from_plot"] = old.data["_copied_from_plot"]
                for field_def in definitions:
                    value = props.get(field_def["key"])
                    if value is None or value == "":
                        if field_def["required"]:
                            raise UserError(
                                f"小区缺少必填字段：{field_def['label']}", "required_plot_field"
                            )
                        continue
                    invalid = field_def["type"] == "number" and (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                    )
                    invalid = (
                        invalid
                        or field_def["type"] == "enum"
                        and value not in field_def["enumeration"]
                    )
                    if field_def["type"] == "date":
                        from datetime import date

                        try:
                            date.fromisoformat(str(value))
                        except ValueError:
                            invalid = True
                    if invalid:
                        raise UserError(
                            f"小区字段格式无效：{field_def['label']}", "invalid_plot_field"
                        )
                props.update(
                    {
                        "experiment_code": old.data.get("experiment_code", experiment["code"])
                        if old
                        else experiment["code"],
                        "field_code": field["code"],
                        "area_m2": area,
                        "bbox": list(geographic.bounds),
                        "centroid_lon": geographic.centroid.x,
                        "centroid_lat": geographic.centroid.y,
                        "region_code": project["data"]["region_code"],
                    }
                )
                prepared.append(
                    {
                        "id": identifier,
                        "observation_id": request.observation_id,
                        "field_id": field_id,
                        "plot_code": code,
                        "plot_seq": sequence,
                        "geom": mapping(geom),
                        "crs": request.crs,
                        "data": props,
                        "created_at": old.created_at if old else now(),
                        "updated_at": now(),
                    }
                )
                geometries.append(geom)
            warnings = []
            if request.recode.keys() - used_ids:
                raise UserError("编码调整须包含对应的小区", "invalid_plot_selection")
            tree = STRtree(geometries)
            for index, geom in enumerate(geometries):
                for other in tree.query(geom, predicate="intersects"):
                    if other > index and area_m2(geom.intersection(geometries[other]), crs) > 0.01:
                        warnings.append(
                            f"{prepared[index]['plot_code']} / {prepared[other]['plot_code']}"
                        )
            if warnings and not request.ignore_overlaps:
                raise UserError(
                    "小区存在重叠：" + "、".join(warnings[:5]), "overlapping_plots", 409
                )
            session.execute(delete(Plot).where(Plot.observation_id == request.observation_id))
            session.add_all(Plot(**item) for item in prepared)
            row = session.get(Entity, request.observation_id)
            assert row is not None
            row.data = row.data | {"plot_revision": request.revision + 1}
            self.ws.audit(
                session,
                "plots.save",
                request.observation_id,
                {"count": len(prepared), "overlap_ignored": request.ignore_overlaps, "recode": request.recode,
                 "actor": actor, "run_id": run_id, "base_revision": request.revision,
                 "revision": request.revision + 1},
            )
            if actor == "human":
                session.add(RunEvent(run_id=run_id, data={
                    "schema_version": 1, "at": now(), "workspace_id": project["id"],
                    "run_id": run_id, "type": "manual.operation", "payload": {
                        "run_id": run_id, "actor": "human", "operation": "plots.save",
                        "observation_id": request.observation_id, "base_revision": request.revision,
                        "revision": request.revision + 1,
                    },
                }))
            else:
                session.add(RunEvent(run_id=run_id, data={
                    "schema_version": 1, "at": now(), "workspace_id": project["id"],
                    "run_id": run_id, "type": "domain.changed", "payload": {
                        "run_id": run_id, "actor": actor, "operation": "plots.save",
                        "observation_id": request.observation_id, "revision": request.revision + 1,
                    },
                }))
            if on_saved:
                on_saved(session, request.revision + 1)
            session.flush()
        result = self.collection(request.observation_id)
        result["warnings"] = warnings
        return result

    def apply(self, source_id: str, target_id: str) -> dict:
        with self.ws.session() as session:
            source = self.ws.get("observation", source_id)
            target = self.ws.get("observation", target_id)
            if source["parent_id"] != target["parent_id"] or source_id == target_id:
                raise UserError("只能在同一实验的不同观测间应用小区", "experiment_mismatch")
            if session.scalar(select(Plot).where(Plot.observation_id == target_id)):
                raise UserError("目标观测已有小区", "target_not_empty", 409)
            fields = {row["code"]: row["id"] for row in self.ws.list("field", target_id)}
            for row in session.scalars(select(Plot).where(Plot.observation_id == source_id)):
                field = self.ws.get("field", row.field_id)
                if field["code"] not in fields:
                    new = Entity(
                        id=uid(),
                        kind="field",
                        parent_id=target_id,
                        code=field["code"],
                        name=field["name"],
                        data=field["data"] | {"observation_id": target_id},
                        created_at=now(),
                        updated_at=now(),
                    )
                    session.add(new)
                    session.flush()
                    fields[field["code"]] = new.id
                session.add(
                    Plot(
                        id=uid(),
                        observation_id=target_id,
                        field_id=fields[field["code"]],
                        plot_code=row.plot_code,
                        plot_seq=row.plot_seq,
                        geom=row.geom,
                        crs=row.crs,
                        data=row.data | {"_copied_from_plot": row.id},
                        created_at=now(),
                        updated_at=now(),
                    )
                )
            target_row = session.get(Entity, target_id)
            assert target_row is not None
            target_row.data = target_row.data | {"plot_revision": self.revision(target_id) + 1}
            self.ws.audit(session, "plots.apply", target_id, {"source": source_id})
            session.add(RunEvent(data={
                "schema_version": 1, "at": now(), "workspace_id": self.ws.binding()["workspace_id"],
                "type": "domain.changed", "payload": {"operation": "plots.apply", "observation_id": target_id,
                                                      "revision": target_row.data["plot_revision"]},
            }))
        return self.collection(target_id)
