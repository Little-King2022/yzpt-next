from __future__ import annotations

import csv
import hashlib
import json
import platform
from pathlib import Path

import numpy as np

from ..core import UserError, inside, now
from .loading import SCALES, file_sha256, load_points, signature
from .schemas import PointCloudRequest, PointCloudResult


def __getattr__(name: str):
    if name in {"METHOD_VERSION", "extract_leaves"}:
        from .kernel import METHOD_VERSION, extract_leaves

        globals().update(METHOD_VERSION=METHOD_VERSION, extract_leaves=extract_leaves)
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def run(root: Path, params: dict, progress) -> dict:
    import scipy

    from .kernel import METHOD_VERSION, extract_leaves

    request = PointCloudRequest.model_validate({key: value for key, value in params.items()
                                               if not key.startswith("_")})
    source = inside(root, params["_input"]["path_rel"])
    if signature(source) != params["_input"]["file_signature"]:
        raise UserError("点云输入已改变，请重新提交", "input_changed", 409)
    digest = file_sha256(source)
    points, metadata = load_points(source, request, progress,
                                   clip_geometry=(params.get("_plot") or {}).get("clip_geometry"))
    leaves, diagnostics = extract_leaves(points, request, progress)
    if signature(source) != params["_input"]["file_signature"]:
        raise UserError("点云在计算期间发生变化", "input_changed", 409)
    warnings = ["当前结果为点云骨架叶片候选，未经人工叶片真值验证，不代表完整植株叶片数量",
                "点云未执行土壤、茎与叶的语义分类，候选也可能来自非叶片结构",
                "弧长和弦长以候选分支为起点；倾角为分支弦向与垂直Z轴的锐角",
                "叶宽为路径局部横截面的5–95%投影跨度均值，邻叶混叠和采样密度可能影响结果"]
    if "assum" in request.unit_source.lower() or "假设" in request.unit_source:
        warnings.append("本次坐标单位为验证假设，长度数值不能作为已确认的物理测量精度")
    if (params.get("_plot") or {}).get("association") == "user_confirmed_unverified":
        warnings.append("小区关联由用户确认样本来源，尚未经过空间坐标核验")
        for leaf in leaves:
            leaf.qc.append("plot_association_unverified")
    if metadata["reservoir_sampled"]:
        warnings.append("点云超出保留容量，已使用固定随机种子的均匀蓄水池采样")
    if metadata["invalid_coordinate_count"]:
        warnings.append(f"剔除{metadata['invalid_coordinate_count']}条非有限XYZ坐标")
    if metadata["voxel_size_adjusted"]:
        warnings.append("体素大小按目标点数自适应增大，实际大小已记录")
    if diagnostics["truncated_candidates"]:
        warnings.append(f"按显式候选上限保留最高的{len(leaves)}个候选，另有{diagnostics['truncated_candidates']}个未输出")
    if any("stem_not_separated" in leaf.qc for leaf in leaves):
        warnings.append("部分候选未能分离公共茎段，路径长度可能包含茎段")
    if any(leaf.width_mm is None for leaf in leaves):
        warnings.append("部分候选横截面无法分辨，叶宽保留为缺失值")
    job_id = params["_job_id"]
    base = f"results/pointcloud/{job_id}"
    staging = inside(root, f"cache/{job_id}/pointcloud")
    staging.mkdir(parents=True, exist_ok=True)
    files = [f"{base}/result.json", f"{base}/leaves.csv", f"{base}/leaf-curves.geojson"]
    plot = params.get("_plot")

    def mean(field):
        values = [getattr(leaf, field) for leaf in leaves if getattr(leaf, field) is not None]
        return float(np.mean(values)) if values else None

    result = PointCloudResult(
        id="pointcloud:" + job_id, job_id=job_id, observation_id=request.observation_id,
        dataset_id=request.dataset_id, plot_id=plot["id"] if plot else None,
        plot_code=plot["plot_code"] if plot else None, created_at=now(), method_version=METHOD_VERSION,
        input_sha256=digest, coordinate_unit=request.coordinate_unit,
        scale_to_m=SCALES[request.coordinate_unit], unit_source=request.unit_source, request=request,
        source_point_count=metadata["source_point_count"], roi_point_count=metadata["roi_point_count"],
        processed_point_count=len(points), component_count=diagnostics["graph_component_count"],
        leaf_count=len(leaves), average_length_arc_mm=mean("length_arc_mm"),
        average_length_straight_mm=mean("length_straight_mm"), average_width_mm=mean("width_mm"),
        average_angle_vertical_deg=mean("angle_vertical_deg"), leaves=leaves, warnings=warnings,
        diagnostics=metadata | diagnostics | {
            "curve_coordinates": "local_meters", "environment": {"python": platform.python_version(),
                "numpy": np.__version__, "scipy": scipy.__version__},
            "legacy_changes": ["bounded deterministic sampling", "all DBSCAN tip clusters; no fixed three leaves",
                "Euclidean directed growth weights", "shared stem prefix removed when identifiable",
                "arc-distance resampling", "local transverse width instead of XY bounding range",
                "explicit units; null or error instead of silent zero"],
        }, files=files,
    )
    (staging / "result.json").write_text(result.model_dump_json(indent=2), "utf-8")
    with (staging / "leaves.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["candidate_id", "component", "length_arc_mm", "length_straight_mm",
                         "width_mm", "angle_to_vertical_deg", "qc"])
        writer.writerows([leaf.id, leaf.component, leaf.length_arc_mm, leaf.length_straight_mm,
                          leaf.width_mm, leaf.angle_vertical_deg, ";".join(leaf.qc)] for leaf in leaves)
    origin = np.asarray(metadata["origin_source"])
    scale = metadata["scale_to_m"]
    geometry = {"type": "FeatureCollection", "coordinate_unit": request.coordinate_unit,
                "source_crs": metadata["source_crs"], "features": [{
                    "type": "Feature", "id": leaf.id, "geometry": {"type": "LineString",
                        "coordinates": (np.asarray(leaf.path) / scale + origin).tolist()},
                    "properties": leaf.model_dump(exclude={"path", "width_samples"}),
                } for leaf in leaves]}
    (staging / "leaf-curves.geojson").write_text(json.dumps(geometry, ensure_ascii=False, allow_nan=False), "utf-8")
    measurements = []
    if plot:
        quantities = [
            ("leaf_length_arc", "叶长（骨架弧长）", "mm", "length_arc_mm"),
            ("leaf_length_straight", "叶长（分支弦长）", "mm", "length_straight_mm"),
            ("leaf_width", "叶宽（横截面）", "mm", "width_mm"),
            ("leaf_angle_vertical", "叶倾角（相对垂直）", "deg", "angle_vertical_deg"),
        ]
        for trait, label, unit, field in quantities:
            values = [getattr(leaf, field) for leaf in leaves if getattr(leaf, field) is not None]
            identity = hashlib.sha256(f"{job_id}:{plot['id']}:{trait}".encode()).hexdigest()
            measurements.append({
                "id": identity, "observation_id": request.observation_id,
                "experiment_id": params["_observation"]["experiment_id"],
                "observed_at": params["_observation"]["observed_at"], "plot_id": plot["id"],
                "plot_code": plot["plot_code"], "plot_properties": plot["properties"],
                "trait": trait, "trait_label": label, "unit": unit,
                "value": float(np.mean(values)) if values else None,
                "mean": float(np.mean(values)) if values else None,
                "min": min(values) if values else None, "max": max(values) if values else None,
                "std": float(np.std(values)) if values else None, "count": len(values),
                "valid_pixel_count": 0, "vegetation_pixel_count": None,
                "qc": sorted({flag for leaf in leaves for flag in leaf.qc}),
                "job_id": job_id, "algorithm_run_id": result.id, "algorithm_version": METHOD_VERSION,
                "plot_revision": params["_observation"]["plot_revision"], "dataset_id": request.dataset_id,
                "input_sha256": digest, "geometry_sha256": plot["geometry_sha256"],
                "geometry_version": plot.get("geometry_version"),
                "sampling_geometry": plot.get("clip_geometry"), "sampling_crs": plot.get("sampling_crs"),
                "source_dependency": params.get("_source_dependency"),
                "params": request.model_dump(), "sample_unit": "leaf_candidate",
            })
    progress(0.95, "登记点云成果")
    return {"pointcloud_result": result.model_dump(), "files": files, "measurements": measurements,
            "staged": {(staging / name).relative_to(root).as_posix(): f"{base}/{name}"
                       for name in ("result.json", "leaves.csv", "leaf-curves.geojson")}}
