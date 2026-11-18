from __future__ import annotations

import hashlib
import json
import re

import numpy as np

from ..core import UserError, inside, now
from ..db import Entity, Plot, Workspace
from ..pointcloud.loading import signature
from ..pointcloud.schemas import PointCloudInputView, PointCloudRequest, PointCloudResult
from .phenotyping import current_source, observation_geometry


def inspect_pointcloud(workspace: Workspace, dataset_id: str) -> PointCloudInputView:
    """Read a LAS header or a bounded text prefix, never an entire scene."""
    dataset = workspace.get("dataset", dataset_id)
    if dataset["data"].get("kind") != "pointcloud":
        raise UserError("须选择点云数据集", "invalid_pointcloud_dataset")
    path = inside(workspace.require(), dataset["data"]["path_rel"])
    if not path.is_file():
        raise UserError("点云文件不存在", "input_missing")
    details = dict(dataset_id=dataset_id, observation_id=dataset["parent_id"], name=dataset["name"],
                   format=path.suffix.lower().lstrip("."), size_bytes=path.stat().st_size,
                   point_count=None, bounds=None, crs=None, coordinate_unit=None,
                   unit_evidence="文本坐标不自带长度单位，须由数据来源确认")
    if path.suffix.lower() in {".las", ".laz"}:
        import laspy

        try:
            with laspy.open(path) as cloud:
                crs = cloud.header.parse_crs()
                unit = None
                if crs is not None and crs.is_projected and crs.axis_info:
                    conversion = crs.axis_info[0].unit_conversion_factor
                    unit = next((key for key, value in {"m": 1, "cm": 0.01, "mm": 0.001}.items()
                                 if np.isclose(value, conversion, rtol=1e-6)), None)
                details |= {"point_count": int(cloud.header.point_count),
                            "bounds": [*cloud.header.mins.tolist(), *cloud.header.maxs.tolist()],
                            "crs": crs.to_string() if crs else None, "coordinate_unit": unit,
                            "unit_evidence": "LAS坐标系的水平轴单位；Z轴单位仍须核对数据来源" if unit
                            else "LAS未提供可确认的线性坐标单位，须由数据来源确认"}
        except Exception as error:
            raise UserError("无法读取LAS/LAZ文件头", "invalid_pointcloud") from error
    elif path.suffix.lower() in {".txt", ".xyz"}:
        points = []
        with path.open("rb") as stream:
            for _ in range(10000):
                raw = stream.readline(4096)
                if not raw:
                    break
                if len(raw) >= 4096:
                    raise UserError("点云文本行长度异常", "invalid_pointcloud")
                try:
                    text = raw.decode("utf-8-sig").strip()
                except UnicodeDecodeError:
                    text = raw.decode("gb18030", errors="replace").strip()
                if not text or text.startswith("#"):
                    continue
                try:
                    values = [float(value) for value in re.split(r"[\s,;]+", text)[:3]]
                except ValueError as error:
                    raise UserError("点云文本前缀含无效XYZ坐标", "invalid_pointcloud") from error
                if len(values) != 3:
                    raise UserError("点云文本至少需要3列XYZ坐标", "invalid_pointcloud")
                if np.isfinite(values).all():
                    points.append(values)
        if points:
            sample = np.asarray(points)
            details["bounds"] = [*sample.min(axis=0).tolist(), *sample.max(axis=0).tolist()]
        details |= {"sample_point_count": len(points), "sample_only": True,
                    "warnings": ["范围来自最多一万行文本采样，不代表完整点云范围或总点数"]}
    else:
        raise UserError("叶片点云支持TXT、XYZ、LAS或LAZ", "unsupported_pointcloud")
    return PointCloudInputView.model_validate(details)


def prepare_pointcloud(workspace: Workspace, body: PointCloudRequest) -> dict:
    with workspace.lock:
        observation = workspace.get("observation", body.observation_id)
        dataset = workspace.get("dataset", body.dataset_id)
        if dataset["parent_id"] != body.observation_id or dataset["data"].get("kind") != "pointcloud":
            raise UserError("须选择当前观测的点云数据集", "invalid_pointcloud_dataset")
        source = inside(workspace.require(), dataset["data"]["path_rel"])
        if not source.is_file():
            raise UserError("点云文件不存在", "input_missing")
        plot = None
        if body.plot_id:
            with workspace.session() as session:
                row = session.get(Plot, body.plot_id)
                if row is None or row.observation_id != body.observation_id:
                    raise UserError("须选择当前观测已保存的小区", "plot_id_mismatch")
                plot = {"id": row.id, "plot_code": row.plot_code, "properties": row.data,
                        "geometry": row.geom, "crs": row.crs,
                        "geometry_sha256": hashlib.sha256(json.dumps(row.geom, sort_keys=True)
                                                          .encode()).hexdigest()}
            _, versions = observation_geometry(workspace, body.observation_id)
            plot["geometry_version"] = versions[body.plot_id]
            source_crs = None
            if source.suffix.lower() in {".las", ".laz"}:
                import laspy

                with laspy.open(source) as cloud:
                    source_crs = cloud.header.parse_crs()
                    cloud_bounds = [*cloud.header.mins.tolist(), *cloud.header.maxs.tolist()]
            if source_crs is not None:
                from pyproj import CRS, Transformer
                from shapely import force_2d, transform
                from shapely.geometry import box, mapping, shape

                plot_crs = CRS.from_user_input(plot["crs"])
                if plot_crs.is_compound:
                    plot_crs = plot_crs.sub_crs_list[0]
                transformer = Transformer.from_crs(plot_crs, source_crs, always_xy=True)
                polygon = transform(force_2d(shape(plot["geometry"])), lambda coordinates:
                    np.column_stack(transformer.transform(coordinates[:, 0], coordinates[:, 1])))
                extent = box(cloud_bounds[0], cloud_bounds[1], cloud_bounds[3], cloud_bounds[4])
                if not polygon.intersects(extent):
                    raise UserError("点云范围与所选小区没有空间交集", "pointcloud_plot_no_overlap")
                plot["clip_geometry"] = mapping(polygon)
                plot["sampling_crs"] = source_crs.to_string()
                plot["association"] = "spatially_cropped"
            elif body.association_source == "user_confirmed":
                plot["association"] = "user_confirmed_unverified"
            else:
                raise UserError("本地点云没有可核验坐标系，关联小区须明确确认样本来源",
                                "pointcloud_association_confirmation_required")
        return body.model_dump() | {
            "_input": {"path_rel": dataset["data"]["path_rel"],
                       "dataset_revision": dataset["updated_at"], "file_signature": signature(source)},
            "_observation": {"id": observation["id"], "experiment_id": observation["parent_id"],
                             "observed_at": observation["data"]["observed_at"],
                             "plot_revision": observation["data"].get("plot_revision", 0)},
            "_plot": plot, "_source_dependency": current_source(workspace, dataset),
        }


def submit_pointcloud(workspace: Workspace, jobs, body: PointCloudRequest, *,
                      operation_key: str | None = None, owner_run_id: str | None = None,
                      request_hash: str | None = None) -> dict:
    with workspace.lock:
        params = prepare_pointcloud(workspace, body)
        if request_hash:
            params["_agent_request_hash"] = request_hash
        return jobs.submit("pointcloud_traits", body.title or "点云叶片参数", params,
                           operation_key=operation_key, owner_run_id=owner_run_id)


def list_pointcloud_results(workspace: Workspace, observation_id: str | None = None) -> list[PointCloudResult]:
    if observation_id:
        workspace.get("observation", observation_id)
    return [PointCloudResult.model_validate(row["data"])
            for row in workspace.list("pointcloud_result", observation_id)]


def publish_pointcloud(workspace: Workspace, session, job_id: str, job_data: dict, payload: dict) -> None:
    result = PointCloudResult.model_validate(payload["pointcloud_result"])
    stamp = now()
    if session.get(Entity, result.id) is None:
        session.add(Entity(id=result.id, kind="pointcloud_result", parent_id=result.observation_id,
                           name=result.request.title or "点云叶片参数", data=result.model_dump(),
                           created_at=stamp, updated_at=stamp))
    for row in payload.get("measurements", []):
        if session.get(Entity, row["id"]) is None:
            session.add(Entity(id=row["id"], kind="trait_measurement", parent_id=result.observation_id,
                               name=row["trait_label"], data=row, created_at=stamp, updated_at=stamp))
    payload["pointcloud_result_id"] = result.id
    payload["measurement_ids"] = [row["id"] for row in payload.get("measurements", [])]
    workspace.audit(session, "pointcloud.output", result.id, {"job_id": job_id})
