from __future__ import annotations

from pathlib import Path
from typing import Callable

import rasterio
from loguru import logger

from ..core import UserError, inside
from .kernel import convert, raster_tool


def run(root: Path, params: dict, progress: Callable) -> dict:
    from ..gis import import_data
    from .plot_crops import split

    if params["tool"] == "plot_split":
        return split(root, params, progress)
    staging = inside(root, f"cache/{params['_job_id']}")
    staging.mkdir(parents=True, exist_ok=True)
    inputs = params["inputs"]
    groups = [inputs] if params["tool"] in ("mosaic", "stack", "registration") else [[item] for item in inputs]
    result: dict = {"items": [], "datasets": [], "staged": {}, "exports": {}}
    for i, group in enumerate(groups):

        def report(value, message):
            progress((i + value) / len(groups), f"第 {i + 1}/{len(groups)} 项 · {message}")

        exports = {}
        try:
            paths = [
                Path(item["path"]) if item.get("path") else inside(root, item["path_rel"])
                for item in group
            ]
            item_params = params | {"inputs": group}
            working = staging / f"work-{i}.tif"
            diagnostics = None
            if params["tool"] == "convert":
                suffix = {
                    "GeoTIFF": ".tif",
                    "COG": ".tif",
                    "ERDAS IMG": ".img",
                    "ENVI": ".dat",
                    "PNG": ".png",
                    "JPEG": ".jpg",
                }[params["format"]]
                export_dir = staging / f"export-{i}"
                export_dir.mkdir()
                # Separate staging directory keeps all GDAL sidecars together.
                filename = (params.get("name") or group[0].get("name") or paths[0].stem) + suffix
                if Path(filename).name != filename or any(c in filename for c in '<>:"/\\|?*'):
                    raise UserError("输出名称无效", "invalid_name")
                working = export_dir / filename
                convert(paths[0], working, params["format"], lambda v, m: report(v * 0.7, m))
                for file in export_dir.iterdir():
                    target = Path(params["output_directory"]) / file.name
                    if target.exists() or str(target) in result["exports"].values():
                        raise UserError(f"输出文件已存在：{target.name}", "output_exists")
                    exports[file.relative_to(root).as_posix()] = str(target)
                if not params.get("add_to_observation"):
                    result["exports"].update(exports)
                    report(1, "转换完成")
                    result["items"].append(
                        {
                            "state": "succeeded",
                            "input": group,
                            "output_path": str(Path(params["output_directory"]) / working.name),
                        }
                    )
                    continue
            elif params["tool"] in ("atmospheric", "radiometric"):
                from .radiometry import correct

                diagnostics = correct(paths[0], working, item_params, lambda v, m: report(v * 0.7, m))
            elif params["tool"] in ("geometric", "registration"):
                from .spatial_corrections import spatial_correction

                matching = None
                if item_params.get("method") == "automatic":
                    from .registration_matching import match_points

                    points, matching = match_points(paths, lambda v, m: report(v * 0.25, m))
                    item_params = item_params | {"method": "affine", "points": points}
                start = 0.25 if matching else 0
                diagnostics = spatial_correction(paths, working, item_params, lambda v, m: report(start + v * (0.7 - start), m))
                if matching:
                    diagnostics.update(method="automatic", matching=matching)
            else:
                raster_tool(paths, working, item_params, lambda v, m: report(v * 0.7, m))
            imported = import_data(
                root,
                {"path": str(working), "kind": "raster", "_job_id": params["_job_id"]},
                lambda v, m: report(0.7 + v * 0.3, m),
            )
            dataset = imported["dataset"]
            name = params.get("name") or group[0].get("name") or paths[0].stem
            if params["tool"] == "standardize":
                name = params["name_template"].format(name=name, **params["_naming"])
            dataset.update(
                name=name,
                role="derived",
                observation_id=params.get("target_observation_id") or params["observation_id"],
            )
            dataset["meta"]["provenance"] = provenance(params, group)
            if diagnostics is not None:
                from pyproj import CRS

                axes = CRS.from_user_input(dataset["crs"]).axis_info
                if axes:
                    dataset["meta"]["horizontal_unit"] = axes[0].unit_name
                source_meta = params["_source_metadata"]
                if params["tool"] in ("geometric", "registration"):
                    dataset["meta"].update(source_meta)
                else:
                    dataset["meta"].update(physical_quantity=diagnostics["output_quantity"], unit=diagnostics["unit"])
                    bands = source_meta.get("bands", [])
                    selected = [b["source_band"] for b in diagnostics["bands"]]
                    if bands and max(selected) <= len(bands):
                        dataset["meta"]["bands"] = [dict(bands[index - 1], index=i + 1) for i, index in enumerate(selected)]
                dataset["meta"]["provenance"]["diagnostics"] = diagnostics
            if params.get("_sensor_bands"):
                if len(params["_sensor_bands"]) != dataset["meta"]["count"]:
                    raise UserError("传感器波段数与合成结果不一致", "sensor_band_mismatch")
                dataset["meta"]["bands"] = params["_sensor_bands"]
            result["exports"].update(exports)
            result["datasets"].append(dataset)
            result["staged"].update(imported["staged"])
            result["items"].append(
                {"state": "succeeded", "input": group, "dataset_id": dataset["id"]}
            )
        except Exception as error:
            logger.exception("Preprocessing item failed")
            message = (
                error.title if isinstance(error, UserError) else "影像处理失败，请检查输入与参数"
            )
            result["items"].append(
                {
                    "state": "failed",
                    "input": group,
                    "message": message,
                    "error_code": error.code if isinstance(error, UserError) else "item_failed",
                }
            )
        progress((i + 1) / len(groups), f"第 {i + 1}/{len(groups)} 项")
    result["all_failed"] = all(item["state"] == "failed" for item in result["items"])
    return result


def provenance(params: dict, inputs: list[dict]) -> dict:
    import pyproj

    return {
        "tool": params["tool"],
        "params": {k: v for k, v in params.items() if not k.startswith("_")},
        "inputs": [item["dataset_id"] for item in inputs if item.get("dataset_id")],
        "job_id": params["_job_id"],
        "versions": {
            "rasterio": rasterio.__version__,
            "gdal": rasterio.__gdal_version__,
            "pyproj": pyproj.__version__,
        },
    }
