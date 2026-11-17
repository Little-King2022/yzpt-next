from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np

from ..core import UserError
from .schemas import PointCloudRequest

SCALES = {"m": 1.0, "cm": 0.01, "mm": 0.001}


def signature(path: Path) -> dict:
    stat = path.stat()
    return {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _text_chunks(path: Path):
    encoding = "utf-8-sig"
    try:
        with path.open(encoding=encoding) as stream:
            while stream.read(1024 * 1024):
                pass
    except UnicodeDecodeError:
        encoding = "gb18030"
    points = []
    try:
        with path.open(encoding=encoding) as stream:
            for number, line in enumerate(stream, 1):
                text = line.strip()
                if not text or text.startswith("#"):
                    continue
                fields = re.split(r"[\s,;]+", text)
                if len(fields) < 3:
                    raise UserError(f"点云第{number}行少于3列XYZ坐标", "invalid_pointcloud")
                try:
                    points.append([float(value) for value in fields[:3]])
                except ValueError as error:
                    raise UserError(f"点云第{number}行含无效坐标", "invalid_pointcloud") from error
                if len(points) >= 50000:
                    yield np.asarray(points, dtype="float64")
                    points = []
    except UnicodeError as error:
        raise UserError("点云文本编码无效，支持UTF-8或GB18030", "invalid_pointcloud_encoding") from error
    if points:
        yield np.asarray(points, dtype="float64")


def load_points(path: Path, request: PointCloudRequest, progress=lambda *_: None, *,
                clip_geometry: dict | None = None) -> tuple[np.ndarray, dict]:
    """Read all source records, retaining a bounded deterministic reservoir for geometry."""
    source_crs = None
    las = None
    if path.suffix.lower() in {".las", ".laz"}:
        import laspy

        try:
            las = laspy.open(path)
            source_crs = las.header.parse_crs()
            if source_crs is not None and source_crs.is_geographic:
                raise UserError("经纬度点云须先转换为线性坐标", "pointcloud_linear_coordinates_required")
            if source_crs is not None and source_crs.axis_info:
                declared = SCALES[request.coordinate_unit]
                actual = source_crs.axis_info[0].unit_conversion_factor
                if not np.isclose(declared, actual, rtol=1e-6):
                    raise UserError("所选坐标单位与LAS坐标系单位不一致", "pointcloud_unit_mismatch")
            chunks = (np.column_stack((chunk.x, chunk.y, chunk.z))
                      for chunk in las.chunk_iterator(250000))
        except UserError:
            if las:
                las.close()
            raise
        except Exception as error:
            if las:
                las.close()
            raise UserError("无法读取LAS/LAZ点云，请检查文件完整性", "invalid_pointcloud") from error
    elif path.suffix.lower() in {".txt", ".xyz"}:
        chunks = _text_chunks(path)
    else:
        raise UserError("叶片点云支持TXT、XYZ、LAS或LAZ", "unsupported_pointcloud")
    limit = min(200000, request.target_points * 4)
    retained = np.empty((0, 3), dtype="float64")
    priorities = np.empty(0)
    random = np.random.default_rng(0)
    total = roi_count = invalid = 0
    bounds = np.asarray(request.bounds) if request.bounds else None
    polygon = None
    if clip_geometry:
        from shapely.geometry import shape

        polygon = shape(clip_geometry)
    try:
        for chunk in chunks:
            total += len(chunk)
            finite = np.isfinite(chunk).all(axis=1)
            invalid += int((~finite).sum())
            chunk = chunk[finite]
            if bounds is not None:
                chunk = chunk[((chunk >= bounds[:3]) & (chunk <= bounds[3:])).all(axis=1)]
            if polygon is not None:
                from shapely import contains_xy

                chunk = chunk[contains_xy(polygon, chunk[:, 0], chunk[:, 1])]
            roi_count += len(chunk)
            candidate = np.vstack((retained, chunk))
            ranks = np.r_[priorities, random.random(len(chunk))]
            if len(candidate) > limit:
                selected = np.argpartition(ranks, limit - 1)[:limit]
                retained, priorities = candidate[selected], ranks[selected]
            else:
                retained, priorities = candidate, ranks
            progress(0.1, "读取点云")
    except UserError:
        raise
    except Exception as error:
        raise UserError("点云读取失败，请检查文件完整性", "invalid_pointcloud") from error
    finally:
        if las:
            las.close()
    if len(retained) < request.min_component_points:
        raise UserError("范围内有效点不足，无法提取叶片骨架", "pointcloud_insufficient_points")
    retained = retained[np.argsort(priorities)]
    origin = retained.min(axis=0)
    scale = SCALES[request.coordinate_unit]
    local = (retained - origin) * scale
    voxel = request.voxel_size_mm / 1000
    original_voxel = voxel
    while True:
        cells = np.floor(local / voxel).astype("int64")
        _, inverse, counts = np.unique(cells, axis=0, return_inverse=True, return_counts=True)
        coordinates = np.column_stack([np.bincount(inverse, weights=local[:, axis]) / counts
                                       for axis in range(3)])
        if len(coordinates) <= request.target_points:
            break
        voxel *= 1.5
    if len(coordinates) < request.min_component_points:
        raise UserError("体素化后有效点不足，请调整体素大小", "pointcloud_insufficient_points")
    return coordinates, {
        "source_point_count": total, "roi_point_count": roi_count,
        "invalid_coordinate_count": invalid, "retained_before_voxel": len(retained),
        "reservoir_limit": limit, "reservoir_sampled": roi_count > limit,
        "origin_source": origin.tolist(), "scale_to_m": scale,
        "source_crs": source_crs.to_string() if source_crs else None,
        "effective_voxel_size_mm": voxel * 1000,
        "voxel_size_adjusted": voxel != original_voxel,
    }
