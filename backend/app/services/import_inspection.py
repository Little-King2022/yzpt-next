"""Bounded import inventory and saved-data audits, without generated database scripts."""
from __future__ import annotations

from pathlib import Path

from shapely.geometry import shape

from ..core import UserError, inside
from .presentation import preview_dataset, raster_role


def source_path(path: str, *, directory: bool = False) -> Path:
    target = Path(path)
    if not target.is_absolute():
        raise UserError("请使用用户指定源目录中的绝对路径", "absolute_source_required")
    target = target.resolve()
    if not (target.is_dir() if directory else target.is_file()):
        raise UserError("源文件夹不存在" if directory else "源文件不存在", "input_missing")
    return target


def list_import_directory(path: str, offset: int = 0) -> dict:
    root = source_path(path, directory=True)
    # One directory at a time, no recursive traversal or following linked folders.
    items = sorted((p for p in root.iterdir() if not p.is_symlink()), key=lambda p: p.name)
    offset = max(0, offset)
    entries = []
    for item in items[offset:offset + 100]:
        info = item.stat()
        entries.append({"path": str(item), "name": item.name, "directory": item.is_dir(),
                        "size_bytes": info.st_size if item.is_file() else None,
                        "mtime_ns": info.st_mtime_ns})
    return {"path": str(root), "entries": entries,
            "next_offset": offset + 100 if offset + 100 < len(items) else None}


def inspect_import_source(path: str) -> dict:
    source = source_path(path)
    stat = source.stat()
    result = {"source_signature": {"path": str(source), "size": stat.st_size,
                                    "mtime_ns": stat.st_mtime_ns}}
    if source.suffix.lower() in {".tif", ".tiff"}:
        import rasterio

        with rasterio.open(source) as src:
            result.update(kind="raster", width=src.width, height=src.height, count=src.count,
                          dtypes=list(src.dtypes), crs=src.crs.to_string() if src.crs else None,
                          bounds=list(src.bounds), resolution=list(src.res),
                          nodata=[str(value) if value is not None else None for value in src.nodatavals],
                          descriptions=list(src.descriptions), units=list(src.units))
    elif source.suffix.lower() in {".shp", ".gpkg", ".geojson", ".json"}:
        import pyogrio

        info = pyogrio.read_info(source)
        family = [source]
        if source.suffix.lower() == ".shp":
            family = sorted(p for p in source.parent.iterdir()
                            if p.is_file() and p.stem.lower() == source.stem.lower())
        suffixes = {p.suffix.lower() for p in family}
        result.update(kind="vector", feature_count=int(info["features"]), crs=info["crs"],
                      geometry_type=info["geometry_type"], fields=list(info["fields"]),
                      files=[str(p) for p in family],
                      missing_sidecars=sorted({".shx", ".dbf", ".prj"} - suffixes)
                      if source.suffix.lower() == ".shp" else [])
    else:
        raise UserError("仅支持 TIFF 与矢量小区文件的元数据检查", "unsupported_import_source")
    return result


def audit_import_observation(ws, plots, observation_id: str) -> dict:
    ws.get("observation", observation_id)
    datasets = ws.list("dataset", observation_id)
    rasters = sorted((d for d in datasets if d["data"].get("kind") == "raster"),
                     key=lambda d: d["data"].get("style", {}).get("order", 0), reverse=True)
    collection = plots.collection(observation_id)
    invalid = empty = 0
    codes = []
    for feature in collection["features"]:
        geom = shape(feature["geometry"])
        empty += int(geom.is_empty)
        invalid += int(not geom.is_valid)
        codes.append(feature["properties"].get("plot_code"))
    warnings = []
    if invalid or empty:
        warnings.append("存在无效或空小区几何")
    if len(codes) != len(set(codes)):
        warnings.append("存在重复小区编码")
    roles = [raster_role(d["data"]) for d in rasters]
    if "rgb" in roles and "dsm" in roles and max(i for i, r in enumerate(roles) if r == "rgb") > min(i for i, r in enumerate(roles) if r == "dsm"):
        warnings.append("DSM 位于部分 RGB 图层上方")
    missing = []
    for dataset in datasets:
        if reference := dataset["data"].get("path_rel"):
            try:
                exists = inside(ws.require(), reference).is_file()
            except UserError:
                exists = False
            if not exists:
                missing.append(dataset["id"])
    if missing:
        warnings.append("存在缺失的数据集文件")
    jobs = [row for row in ws.list("job")
            if row["data"].get("params", {}).get("observation_id") == observation_id
            and row["data"].get("type") in {"import", "vector_import"}]
    return {"observation_id": observation_id, "plot_count": len(codes),
            "distinct_plot_code_count": len(set(codes)), "plot_revision": collection["revision"],
            "plot_crs": collection["crs"], "invalid_geometry_count": invalid,
            "empty_geometry_count": empty, "manual_draft_count": len(ws.list("draft", observation_id)),
            "preview_dataset_id": preview_dataset(datasets), "missing_dataset_ids": missing,
            "rasters_top_to_bottom": [{"id": d["id"], "role": raster_role(d["data"]),
                "source_group": d["data"].get("meta", {}).get("source_group")} for d in rasters],
            "jobs": [{"id": j["id"], "state": j["data"]["state"], "type": j["data"]["type"]}
                     for j in jobs[:100]], "job_count": len(jobs), "jobs_truncated": len(jobs) > 100,
            "warnings": warnings,
            "not_verified": ["gui_rendering_and_selection", "pixel_coregistration", "dsm_vertical_datum",
                             "cross_date_source_id_mapping"]}
