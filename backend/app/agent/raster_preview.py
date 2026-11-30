"""Fast decimated RGB / DSM / vegetation-index raster preview rendering and artifact registration.

Used by both the Personal Bot (across any known project in read-only DB mode) and the Project Agent
so users asking for an observation's RGB/DSM preview image receive a crisp JPEG/PNG deliverable in
sub-second time without ad-hoc script authoring or DOCX wrapping.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Literal

from ..core import UserError, inside, sqlite_readonly_uri
from ..db import Workspace
from .artifacts import register_file

NODATA_BG = (242, 245, 243)


def _slug(text: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", text.strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return cleaned[:72] or "preview"


def _select_raster_dataset(
    datasets: list[dict[str, Any]],
    *,
    dataset_id: str | None,
    data_role: str | None,
) -> dict[str, Any]:
    rasters = [d for d in datasets if (d.get("data") or {}).get("kind") == "raster"]
    if dataset_id:
        for d in datasets:
            if d["id"] == dataset_id:
                if (d.get("data") or {}).get("kind") != "raster":
                    raise UserError("指定的数据集不是栅格影像", "dataset_not_raster", 422)
                return d
        raise UserError("未找到指定的栅格数据集", "dataset_not_found", 404)

    if not rasters:
        raise UserError("该期观测下没有可用的栅格影像数据集", "no_raster_dataset", 404)

    wanted = (data_role or "rgb").strip().lower()
    if wanted and wanted != "any":
        exact = [
            d for d in rasters
            if str(((d.get("data") or {}).get("metadata") or {}).get("data_role") or "").lower() == wanted
        ]
        if exact:
            return exact[0]
        by_name = [d for d in rasters if wanted in d["name"].lower()]
        if by_name:
            return by_name[0]
        if wanted == "rgb":
            multi_band = [
                d for d in rasters
                if int(((d.get("data") or {}).get("metadata") or {}).get("count") or 0) >= 3
            ]
            if multi_band:
                return multi_band[0]
        available_roles = [
            f"{d['name']}({((d.get('data') or {}).get('metadata') or {}).get('data_role') or 'unknown'})"
            for d in rasters
        ]
        raise UserError(
            f"该观测下未找到 {wanted.upper()} 栅格（当前包含：{', '.join(available_roles)}）",
            "raster_role_not_found",
            404,
        )
    return rasters[0]


def _resolve_raster_file(project_root: Path, dataset_row: dict[str, Any]) -> Path:
    ddata = dataset_row.get("data") or {}
    for key in ("path_rel", "path", "source_path"):
        raw = ddata.get(key)
        if not raw:
            continue
        p = Path(str(raw))
        candidate = p if p.is_absolute() else (project_root / p)
        if candidate.is_file():
            return candidate
    fallback = project_root / "rasters" / f"{dataset_row['id']}.tif"
    if fallback.is_file():
        return fallback
    for ext in (".tiff", ".img", ".png", ".jpg"):
        alt = project_root / "rasters" / f"{dataset_row['id']}{ext}"
        if alt.is_file():
            return alt
    raise UserError("栅格影像源文件不存在或已移动", "raster_file_missing", 404)


def _stretch_channel(arr, valid_mask):
    import numpy as np

    if not np.any(valid_mask):
        return np.full(arr.shape, NODATA_BG[0], dtype="uint8")
    vals = arr[valid_mask].astype("float64")
    if arr.dtype == np.uint8:
        p2, p98 = float(np.percentile(vals, 2)), float(np.percentile(vals, 98))
        # Preserve well-exposed uint8 orthomosaics; gently stretch if dynamic range is very narrow.
        if p98 - p2 >= 75 or p98 >= 200:
            out = arr.astype("uint8").copy()
        else:
            out = np.clip((arr.astype("float64") - p2) / max(p98 - p2, 1.0) * 255.0, 0, 255).astype("uint8")
    else:
        p2, p98 = float(np.nanpercentile(vals, 2)), float(np.nanpercentile(vals, 98))
        out = np.clip((arr.astype("float64") - p2) / max(p98 - p2, 1e-6) * 255.0, 0, 255).astype("uint8")
    return out


def _render_single_band(band, valid_mask):
    """Render single-band DSM / index rasters with a clean terrain-chlorophyll ramp."""
    import numpy as np

    h, w = band.shape
    rgb = np.empty((h, w, 3), dtype="uint8")
    rgb[:, :, 0] = NODATA_BG[0]
    rgb[:, :, 1] = NODATA_BG[1]
    rgb[:, :, 2] = NODATA_BG[2]
    if not np.any(valid_mask):
        return rgb
    vals = band[valid_mask].astype("float64")
    lo, hi = float(np.nanpercentile(vals, 2)), float(np.nanpercentile(vals, 98))
    t = np.clip((band.astype("float64") - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
    # 3-stop perceptual ramp: #2B5C8F -> #49A06B -> #F0D264
    low_mask = t <= 0.5
    u1 = t * 2.0
    u2 = (t - 0.5) * 2.0
    r = np.where(low_mask, 43 + (73 - 43) * u1, 73 + (240 - 73) * u2)
    g = np.where(low_mask, 92 + (160 - 92) * u1, 160 + (210 - 160) * u2)
    b = np.where(low_mask, 143 + (107 - 143) * u1, 107 + (100 - 107) * u2)
    rgb[valid_mask, 0] = np.clip(r[valid_mask], 0, 255).astype("uint8")
    rgb[valid_mask, 1] = np.clip(g[valid_mask], 0, 255).astype("uint8")
    rgb[valid_mask, 2] = np.clip(b[valid_mask], 0, 255).astype("uint8")
    return rgb


def _draw_plot_overlays(image, plots: list[tuple[str, str | None]], dataset, out_w: int, out_h: int) -> int:
    from PIL import ImageDraw
    from rasterio.transform import Affine
    from rasterio.warp import transform_geom

    if not plots or not dataset.crs:
        return 0
    scale_x = dataset.width / max(1, out_w)
    scale_y = dataset.height / max(1, out_h)
    preview_transform = dataset.transform @ Affine.scale(scale_x, scale_y)
    inv_transform = ~preview_transform
    draw = ImageDraw.Draw(image)
    drawn = 0
    dst_crs = dataset.crs.to_string()
    for geom_raw, plot_crs in plots:
        try:
            geom = json.loads(geom_raw) if isinstance(geom_raw, str) else geom_raw
            if not isinstance(geom, dict):
                continue
            src_crs = plot_crs or "EPSG:4326"
            if src_crs != dst_crs:
                geom = transform_geom(src_crs, dst_crs, geom)
            gtype = geom.get("type")
            polys = (
                [geom.get("coordinates") or []]
                if gtype == "Polygon"
                else (geom.get("coordinates") or []) if gtype == "MultiPolygon" else []
            )
            for rings in polys:
                if not rings:
                    continue
                exterior = rings[0]
                pts = [inv_transform * (float(pt[0]), float(pt[1])) for pt in exterior if len(pt) >= 2]
                if len(pts) >= 3:
                    draw.line([*pts, pts[0]], fill="#FFE14D", width=max(1, min(out_w, out_h) // 480 + 1))
                    drawn += 1
        except Exception:
            continue
    return drawn


def render_project_raster_preview(
    project_root: Path,
    *,
    output_workspace: Workspace,
    run_id: str,
    observation_id: str | None = None,
    dataset_id: str | None = None,
    data_role: str = "rgb",
    image_format: Literal["jpg", "png"] = "jpg",
    max_side: int = 1600,
    quality: int = 88,
    overlay_plots: bool = False,
) -> dict[str, Any]:
    """Render a decimated true-color or single-band preview from a project's saved raster dataset
    and register it as a public `image_preview` artifact on `output_workspace`."""
    import numpy as np
    import rasterio
    from PIL import Image
    from rasterio.enums import ColorInterp, Resampling

    if not observation_id and not dataset_id:
        raise UserError("请提供 observation_id 或 dataset_id", "missing_preview_target", 422)

    database = project_root / "yzpt.db"
    if not database.is_file():
        raise UserError("未找到目标育种项目数据库", "not_workspace", 404)

    max_side = max(256, min(int(max_side), 3200))
    quality = max(50, min(int(quality), 96))

    with sqlite3.connect(sqlite_readonly_uri(database), uri=True) as conn:
        obs_row = None
        if dataset_id and not observation_id:
            drow = conn.execute(
                "SELECT id, parent_id, name, data FROM entity"
                " WHERE id = ? AND kind = 'dataset' AND deleted_at IS NULL",
                (dataset_id,),
            ).fetchone()
            if not drow:
                raise UserError("未找到指定的数据集", "dataset_not_found", 404)
            observation_id = drow[1]

        if observation_id:
            obs_row = conn.execute(
                "SELECT id, parent_id, name, code, data FROM entity"
                " WHERE id = ? AND kind = 'observation' AND deleted_at IS NULL",
                (observation_id,),
            ).fetchone()
            if not obs_row:
                raise UserError("未找到指定的观测期记录", "observation_not_found", 404)

        ds_rows = conn.execute(
            "SELECT id, parent_id, name, data FROM entity"
            " WHERE parent_id = ? AND kind = 'dataset' AND deleted_at IS NULL ORDER BY created_at ASC",
            (observation_id,),
        ).fetchall() if observation_id else []

        datasets = [
            {
                "id": r[0],
                "parent_id": r[1],
                "name": r[2],
                "data": json.loads(r[3]) if isinstance(r[3], str) else (r[3] or {}),
            }
            for r in ds_rows
        ]
        chosen = _select_raster_dataset(datasets, dataset_id=dataset_id, data_role=data_role)
        plot_rows = (
            conn.execute(
                "SELECT geom, crs FROM plot WHERE observation_id = ?", (observation_id,),
            ).fetchall()
            if overlay_plots and observation_id
            else []
        )

    raster_path = _resolve_raster_file(project_root, chosen)
    obs_data = (json.loads(obs_row[4]) if obs_row and isinstance(obs_row[4], str) else (obs_row[4] if obs_row else {})) or {}
    observed_at = str(obs_data.get("observed_at") or "")
    obs_name = str(obs_row[2]) if obs_row else ""
    dmeta = (chosen.get("data") or {}).get("metadata") or {}
    actual_role = str(dmeta.get("data_role") or ("rgb" if int(dmeta.get("count") or 0) >= 3 else "raster"))

    with rasterio.open(raster_path) as ds:
        scale = max(ds.width, ds.height) / max_side
        out_w = max(1, int(round(ds.width / max(scale, 1.0))))
        out_h = max(1, int(round(ds.height / max(scale, 1.0))))

        if ds.count >= 3:
            rgb_ma = ds.read(
                [1, 2, 3],
                out_shape=(3, out_h, out_w),
                resampling=Resampling.average,
                masked=True,
            )
            valid = ~np.any(np.ma.getmaskarray(rgb_ma), axis=0)
            raw_rgb = np.ma.filled(rgb_ma, 0)

            # Handle 4th band alpha or binary 0/255 mask (common in UAV orthomosaics)
            mask_band_excluded = False
            if ds.count >= 4:
                b4 = ds.read(4, out_shape=(out_h, out_w), resampling=Resampling.nearest, masked=False)
                interp4 = ds.colorinterp[3] if len(ds.colorinterp) >= 4 else ColorInterp.undefined
                uniq = np.unique(b4)
                if interp4 == ColorInterp.alpha or (uniq.size <= 4 and set(uniq.tolist()).issubset({0, 1, 255})):
                    mask_band_excluded = True
                    if uniq.max() > 0:
                        valid = valid & (b4 > 0)

            # Exclude pure 0,0,0 nodata collars if nodata wasn't declared in GeoTIFF header
            if ds.nodata is None and raw_rgb.dtype == np.uint8:
                zero_collar = (raw_rgb[0] == 0) & (raw_rgb[1] == 0) & (raw_rgb[2] == 0)
                if 0.01 < float(zero_collar.mean()) < 0.95:
                    valid = valid & (~zero_collar)

            rgb_img = np.empty((out_h, out_w, 3), dtype="uint8")
            for ch in range(3):
                stretched = _stretch_channel(raw_rgb[ch], valid)
                rgb_img[:, :, ch] = np.where(valid, stretched, NODATA_BG[ch])
        else:
            b1_ma = ds.read(1, out_shape=(out_h, out_w), resampling=Resampling.average, masked=True)
            valid = ~np.ma.getmaskarray(b1_ma) & np.isfinite(np.ma.filled(b1_ma.astype("float64"), np.nan))
            if ds.nodata is not None:
                valid = valid & (np.ma.filled(b1_ma, ds.nodata) != ds.nodata)
            rgb_img = _render_single_band(np.ma.filled(b1_ma.astype("float64"), np.nan), valid)
            mask_band_excluded = False

        valid_ratio = round(float(valid.mean()), 4) if valid.size else 0.0
        pil_image = Image.fromarray(rgb_img, mode="RGB")
        overlaid_count = _draw_plot_overlays(pil_image, plot_rows, ds, out_w, out_h) if overlay_plots else 0
        crs_str = ds.crs.to_string() if ds.crs else None
        bounds_list = [round(float(v), 6) for v in ds.bounds] if ds.bounds else None
        src_size = [int(ds.width), int(ds.height)]
        src_bands = int(ds.count)

    ext = "jpg" if image_format == "jpg" else "png"
    out_dir = inside(output_workspace.require(), "results/previews")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem_parts = [p for p in (obs_name or observed_at, chosen["name"], "plots" if overlaid_count else "preview") if p]
    base_stem = _slug("_".join(stem_parts))
    out_path = out_dir / f"{base_stem}.{ext}"
    suffix_idx = 2
    while out_path.exists():
        out_path = out_dir / f"{base_stem}_{suffix_idx}.{ext}"
        suffix_idx += 1

    if ext == "jpg":
        pil_image.save(out_path, format="JPEG", quality=quality, optimize=True)
    else:
        pil_image.save(out_path, format="PNG", optimize=True)

    artifact = register_file(output_workspace, run_id, out_path, "image_preview")
    sibling_datasets = [
        {
            "id": d["id"],
            "name": d["name"],
            "kind": (d.get("data") or {}).get("kind"),
            "data_role": ((d.get("data") or {}).get("metadata") or {}).get("data_role"),
        }
        for d in datasets
    ]
    return {
        "artifact_id": artifact["id"],
        "openui_image_src": f"artifact:{artifact['id']}",
        "name": out_path.name,
        "format": ext,
        "path_rel": artifact["path_rel"],
        "width": out_w,
        "height": out_h,
        "size_bytes": artifact["size_bytes"],
        "valid_coverage_ratio": valid_ratio,
        "mask_band_excluded": mask_band_excluded,
        "overlaid_plot_count": overlaid_count,
        "observation_id": observation_id,
        "observation_name": obs_name,
        "observed_at": observed_at,
        "dataset_id": chosen["id"],
        "dataset_name": chosen["name"],
        "data_role": actual_role,
        "source_dimensions": src_size,
        "source_band_count": src_bands,
        "crs": crs_str,
        "bounds": bounds_list,
        "observation_datasets": sibling_datasets,
    }
