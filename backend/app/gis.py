from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path
from typing import Callable

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.warp import transform_bounds

from .core import UserError, inside, uid
from .preprocess.kernel import write_cog


def import_data(root: Path, params: dict, progress: Callable) -> dict:
    source = Path(params["path"])
    if not source.is_file():
        raise UserError("所选文件不存在", "input_missing")
    identifier = uid()
    staging = inside(root, f"cache/{params['_job_id']}")
    staging.mkdir(parents=True, exist_ok=True)
    kind = params["kind"]
    progress(0.02, "校验数据")
    if kind != "raster":
        relative = (
            f"{'tables' if kind == 'table' else 'pointclouds'}/{identifier}{source.suffix.lower()}"
        )
        destination = staging / (identifier + source.suffix.lower())
        meta: dict = {}
        if kind == "table":
            if source.suffix.lower() not in (".csv", ".tsv", ".xlsx"):
                raise UserError("表格须为 CSV、TSV 或 XLSX 格式", "unsupported_table")
            if source.suffix.lower() == ".xlsx":
                from openpyxl import load_workbook

                workbook = load_workbook(source, read_only=True, data_only=True)
                preview = staging / (identifier + ".csv")
                try:
                    with preview.open("w", encoding="utf-8-sig", newline="") as stream:
                        writer = csv.writer(stream)
                        for row in workbook.active.iter_rows(values_only=True):
                            writer.writerow(row)
                finally:
                    workbook.close()
                destination = staging / (identifier + ".xlsx")
                meta["preview_rel"] = f"tables/{identifier}.csv"
                readable = preview
            else:
                readable = source
            for encoding in ("utf-8-sig", "gb18030"):
                try:
                    with readable.open(encoding=encoding, newline="") as stream:
                        reader = csv.DictReader(
                            stream, delimiter="\t" if source.suffix.lower() == ".tsv" else ","
                        )
                        meta["columns"] = reader.fieldnames
                        meta["row_count"] = sum(1 for _ in reader)
                        meta["encoding"] = encoding
                    break
                except UnicodeError as error:
                    if encoding == "gb18030":
                        raise UserError("表格编码须为 UTF-8 或 GB18030", "invalid_table_encoding") from error
        elif source.suffix.lower() not in (".las", ".laz", ".txt", ".xyz"):
            raise UserError("点云格式须为 LAS、LAZ、TXT 或 XYZ", "unsupported_pointcloud")
        shutil.copyfile(source, destination)
        progress(0.95, "登记数据")
        staged = {destination.relative_to(root).as_posix(): relative}
        if "preview_rel" in meta:
            staged[preview.relative_to(root).as_posix()] = meta["preview_rel"]
        return {
            "staged": staged,
            "dataset": {
                "id": identifier,
                "kind": kind,
                "name": source.stem,
                "path_rel": relative,
                "format": source.suffix[1:],
                "meta": meta,
                "size_bytes": destination.stat().st_size,
                "role": "source",
            },
        }

    with rasterio.open(source) as src:
        if src.crs is None or src.transform.is_identity:
            raise UserError("该影像没有地理参考，请先做空间配准", "missing_georeference")
        if src.count < 1 or src.width < 1 or src.height < 1:
            raise UserError("影像尺寸或波段无效", "invalid_raster")
        crs = src.crs.to_string()
        bbox = transform_bounds(src.crs, "EPSG:4326", *src.bounds, densify_pts=21)
        meta = {
            "width": src.width,
            "height": src.height,
            "count": src.count,
            "dtype": src.dtypes[0],
            "resolution": list(src.res),
            "nodata": src.nodata if src.nodata is not None and np.isfinite(src.nodata) else None,
            "bands": [
                {"index": i + 1, "name": name or f"Band {i + 1}"}
                for i, name in enumerate(src.descriptions)
            ],
        }
        if len(params.get("sensor_bands", [])) == src.count:
            meta["bands"] = params["sensor_bands"]
        if src.count == 1 and src.units[0]:
            from .phenotyping.height import UNIT_FACTORS, band_unit

            file_unit = band_unit(src)
            if file_unit in UNIT_FACTORS:
                meta["band_unit"] = file_unit
        if params.get("data_role"):
            meta.update(data_role=params["data_role"], source_path=str(source.resolve()),
                        source_group=params.get("source_group"),
                        source_signature=params.get("source_signature"))
            if params["data_role"] in {"dsm", "dtm", "plot_mask"}:
                meta["bands"] = [{"index": i + 1, "name": params["data_role"],
                                  "role": params["data_role"]} for i in range(src.count)]
                if params["data_role"] != "plot_mask" and "band_unit" in meta:
                    meta["vertical_unit"] = meta["band_unit"]
    relative = f"rasters/{identifier}.tif"
    output = staging / (identifier + ".tif")
    progress(0.10, "转换 COG")
    write_cog(source, output)
    progress(0.75, "生成统计")
    with rasterio.open(output) as src:
        height = max(1, int(512 * src.height / max(src.height, src.width)))
        width = max(1, int(512 * src.width / max(src.height, src.width)))
        # Bounded sampling; neither statistics nor thumbnails read the full raster.
        sample = src.read(
            out_shape=(src.count, height, width), masked=True, resampling=Resampling.nearest
        )
        statistics = []
        for band in sample:
            valid = band.compressed()
            valid = valid[np.isfinite(valid)]
            statistics.append(
                {
                    "min": float(valid.min()) if valid.size else 0,
                    "max": float(valid.max()) if valid.size else 1,
                    "p2": float(np.percentile(valid, 2)) if valid.size else 0,
                    "p98": float(np.percentile(valid, 98)) if valid.size else 1,
                    "mean": float(valid.mean()) if valid.size else 0,
                    "std": float(valid.std()) if valid.size else 0,
                }
            )
        meta["statistics"] = statistics
        meta["overviews"] = src.overviews(1)
        rgb = np.zeros((height, width, 3), dtype=np.uint8)
        for channel in range(3):
            index = channel if src.count >= 3 else 0
            low, high = statistics[index]["p2"], statistics[index]["p98"]
            rgb[:, :, channel] = np.clip(
                (sample[index].filled(low) - low) / max(high - low, 1e-9) * 255, 0, 255
            ).astype(np.uint8)
        thumbnail = f"thumbnails/{identifier}.png"
        thumbnail_staged = staging / (identifier + ".png")
        Image.fromarray(rgb).save(thumbnail_staged)
    progress(0.98, "登记数据")
    return {
        "staged": {
            output.relative_to(root).as_posix(): relative,
            thumbnail_staged.relative_to(root).as_posix(): thumbnail,
        },
        "dataset": {
            "id": identifier,
            "kind": "raster",
            "name": source.stem,
            "path_rel": relative,
            "format": "COG",
            "crs": crs,
            "bbox": list(bbox),
            "meta": meta,
            "size_bytes": output.stat().st_size,
            "thumbnail_rel": thumbnail,
            "role": "source",
            "style": {
                "bands": [1, 2, 3] if meta["count"] >= 3 else [1],
                "stretch": "percentile",
                "opacity": 1,
            },
        },
    }


def import_vector(params: dict, progress: Callable, *, root: Path | None = None) -> dict:
    import geopandas as gpd
    import pyogrio

    progress(0.1, "读取小区")
    frame = pyogrio.read_dataframe(params["path"])
    frame = frame.rename(
        columns={
            "exp_code": "experiment_code",
            "region": "region_code",
            "center_lon": "centroid_lon",
            "center_lat": "centroid_lat",
        }
    )
    if frame.crs is None:
        raise UserError("小区文件缺少坐标参考系", "missing_crs")
    if len(frame) > 100000:
        raise UserError("单次导入不能超过十万个小区", "too_many_features")
    if not frame.geom_type.isin(["Polygon", "MultiPolygon"]).all():
        raise UserError("小区文件须包含多边形", "invalid_geometry_type")
    assert isinstance(frame, gpd.GeoDataFrame)
    collection = json.loads(
        frame.to_json(
            drop_id=True,
            default=lambda value: value.tolist() if hasattr(value, "tolist") else str(value),
        )
    )
    collection.update({"crs": frame.crs.to_string(), "revision": 0})
    progress(1, "小区已读取")
    result = {"pending": collection}
    if params.get("retain_source") and root is not None:
        source = Path(params["path"])
        identifier = uid()
        staging = inside(root, f"cache/{params['_job_id']}/vector-source")
        staging.mkdir(parents=True, exist_ok=True)
        extensions = {".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx"}
        sources = ([p for p in source.parent.iterdir() if p.stem == source.stem
                    and p.suffix.lower() in extensions] if source.suffix.lower() == ".shp" else [source])
        staged = {}
        for item in sources:
            destination = staging / item.name
            shutil.copyfile(item, destination)
            staged[destination.relative_to(root).as_posix()] = f"vectors/{identifier}/{item.name}"
        result.update(staged=staged, dataset={
            "id": identifier, "kind": "vector", "name": source.stem,
            "path_rel": f"vectors/{identifier}/{source.name}", "format": source.suffix[1:],
            "crs": frame.crs.to_string(), "role": "source",
            "size_bytes": sum(p.stat().st_size for p in sources),
            "meta": {"data_role": "plot_mask", "feature_count": len(frame),
                     "source_path": str(source.resolve()), "source_signature": params.get("source_signature"),
                     "files": list(staged.values())}})
    return result


def export_vector(root: Path, params: dict, progress: Callable) -> dict:
    import geopandas as gpd
    import pyogrio

    collection = params["collection"]
    if not collection["features"]:
        raise UserError("当前观测没有数字小区", "no_plots")
    progress(0.1, "导出小区")
    frame = gpd.GeoDataFrame.from_features(collection["features"], crs=collection["crs"])
    # DBF cannot store nested attributes. Serialize these without changing scalar fields.
    for column in frame.columns:
        if column != frame.geometry.name:
            frame[column] = frame[column].map(
                lambda v: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
            )
    output = Path(params["path"])
    if output.exists():
        raise UserError("导出文件已存在，请选择新名称", "output_exists", 409)
    staging = inside(root, f"cache/{params['_job_id']}")
    staging.mkdir(parents=True, exist_ok=True)
    if params["format"] == "ESRI Shapefile":
        # Stable, reversible field names within DBF's ten-character limit.
        frame = frame.rename(
            columns={
                "experiment_code": "exp_code",
                "plot_code": "plot_code",
                "centroid_lon": "center_lon",
                "centroid_lat": "center_lat",
                "region_code": "region",
            }
        )
    pyogrio.write_dataframe(frame, staging / output.name, driver=params["format"], encoding="UTF-8")
    progress(1, "小区已导出")
    return {"output_path": str(output)}


def publish_export(root: Path, params: dict) -> None:
    output = Path(params["path"]).resolve()
    staging = inside(root, f"cache/{params['_job_id']}")
    files = list(staging.iterdir())
    allowed = (
        {".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix"}
        if params["format"] == "ESRI Shapefile"
        else {output.suffix.lower()}
    )
    destinations = []
    for source in files:
        if (
            source.stem != output.stem
            or source.suffix.lower() not in allowed
            or not source.is_file()
        ):
            raise UserError("导出文件集无效", "invalid_export")
        target = output.parent / source.name
        if target.exists():
            raise UserError("导出文件已存在，请选择新名称", "output_exists", 409)
        destinations.append((source, target))
    created = []
    try:
        for source, target in destinations:
            source.rename(target)
            created.append(target)
    except OSError:
        for target in created:
            # Only files just created in the explicitly selected output family are rolled back.
            if target.parent == output.parent and target.stem == output.stem:
                target.unlink(missing_ok=True)
        raise
