from __future__ import annotations

import csv
import json
import platform
from contextlib import ExitStack
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.errors import WindowError
from rasterio.features import geometry_mask, geometry_window
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_geom
from rasterio.windows import Window

from ..core import UserError, inside, now
from ..phenotyping import file_hash, signature
from .learning import assign_groups, fit, metrics, position_key
from .samples import digest
from .schemas import RasterRegressionModel, RasterRegressionRequest, RasterRegressionView


def windows(width: int, height: int):
    for row in range(0, height, 512):
        for column in range(0, width, 512):
            yield Window(column, row, min(512, width - column), min(512, height - row))


def factor_values(source, band, semantics, window):
    raw = source.read(band, window=window, masked=True, out_dtype="float64")
    values = np.asarray(raw.data) * semantics["scale"] + semantics["offset"]
    valid = ~np.ma.getmaskarray(raw) & np.isfinite(values)
    return values, valid


def sample_factor(source, band, semantics, row):
    if row.get("geometry"):
        geometry = transform_geom(row["crs"], source.crs, row["geometry"])
        try:
            bounds = geometry_window(source, [geometry])
        except WindowError:
            return None
        count, total = 0, 0.0
        for piece in windows(int(bounds.width), int(bounds.height)):
            window = Window(bounds.col_off + piece.col_off, bounds.row_off + piece.row_off,
                            piece.width, piece.height)
            values, valid = factor_values(source, band, semantics, window)
            valid &= geometry_mask([geometry], values.shape, source.window_transform(window),
                                   invert=True, all_touched=False)
            count += int(valid.sum())
            total += float(values[valid].sum(dtype="float64"))
        return total / count if count else None
    from pyproj import Transformer

    transformer = Transformer.from_crs(row["crs"], source.crs, always_xy=True)
    x, y = transformer.transform(row["x"], row["y"], errcheck=True)
    raster_row, column = source.index(x, y)
    if raster_row < 0 or column < 0 or raster_row >= source.height or column >= source.width:
        return None
    values, valid = factor_values(source, band, semantics, Window(column, raster_row, 1, 1))
    return float(values[0, 0]) if valid[0, 0] else None


def sample_factors(aligned, factors, reference, row):
    if not row.get("geometry"):
        from pyproj import Transformer

        transformer = Transformer.from_crs(row["crs"], reference.crs, always_xy=True)
        x, y = transformer.transform(row["x"], row["y"], errcheck=True)
        raster_row, column = reference.index(x, y)
        if raster_row < 0 or column < 0 or raster_row >= reference.height or column >= reference.width:
            return None, 0
        if reference.dataset_mask(window=Window(column, raster_row, 1, 1))[0, 0] == 0:
            return None, 0
        values = [sample_factor(source, factor["band"], factor["semantics"], row)
                  for source, factor in zip(aligned, factors, strict=True)]
        return (values, 1) if all(value is not None for value in values) else (None, 0)
    geometry = transform_geom(row["crs"], reference.crs, row["geometry"])
    try:
        bounds = geometry_window(reference, [geometry])
    except WindowError:
        return None, 0
    count = 0
    totals = np.zeros(len(factors), dtype="float64")
    for piece in windows(int(bounds.width), int(bounds.height)):
        window = Window(bounds.col_off + piece.col_off, bounds.row_off + piece.row_off,
                        piece.width, piece.height)
        layers = [factor_values(source, factor["band"], factor["semantics"], window)
                  for source, factor in zip(aligned, factors, strict=True)]
        valid = np.logical_and.reduce([layer[1] for layer in layers])
        valid &= geometry_mask([geometry], valid.shape, reference.window_transform(window),
                               invert=True, all_touched=False)
        valid &= reference.dataset_mask(window=window) > 0
        count += int(valid.sum())
        for index, (values, _) in enumerate(layers):
            totals[index] += values[valid].sum(dtype="float64")
    return ((totals / count).tolist(), count) if count else (None, 0)


def run(root: Path, params: dict, progress) -> dict:
    from ..gis import import_data

    request = RasterRegressionRequest.model_validate(params["request"])
    snapshot = json.loads(json.dumps(params["_snapshot"], allow_nan=False))
    factors = snapshot["factors"]
    job_id = params["_job_id"]
    staging = inside(root, f"cache/{job_id}/raster-regression")
    staging.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for index, entry in enumerate([*factors, snapshot["grid"]]):
        path = inside(root, entry["path_rel"])
        if signature(path) != entry["file_signature"]:
            raise UserError("因子或预测网格在提交后发生变化", "regression_input_changed", 409)
        if str(path) not in hashes:
            hashes[str(path)] = file_hash(path)
        entry["sha256"] = hashes[str(path)]
        if "semantics" in entry:
            entry["semantics"]["sha256"] = entry["sha256"]
        progress(0.02 + index / (len(factors) + 1) * 0.08, "校验因子栅格")
    samples = snapshot["samples"]
    warnings = ["回归描述当前样本与因子的统计关系，独立农学有效性未验证"]
    if samples and samples["source"]["kind"] == "measurement":
        warnings.append("小区响应按同一预测网格汇总因子均值；逐像元输出为空间外推，尚无像元级真值验证")
    excluded = list(samples["excluded"]) if samples else []
    rows = []
    result = {"datasets": [], "staged": {}, "files": []}
    with ExitStack() as stack:
        reference = stack.enter_context(rasterio.open(inside(root, snapshot["grid"]["path_rel"])))
        aligned = []
        for factor in factors:
            source = stack.enter_context(rasterio.open(inside(root, factor["path_rel"])))
            vrt = stack.enter_context(WarpedVRT(source, crs=reference.crs,
                transform=reference.transform, width=reference.width, height=reference.height,
                resampling=Resampling.bilinear, dtype="float64", nodata=np.nan))
            aligned.append(vrt)
        if samples:
            for index, row in enumerate(samples["rows"]):
                values, valid_count = sample_factors(aligned, factors, reference, row)
                if values is None:
                    excluded.append({"id": row["id"], "reason": "factor_nodata_or_outside"})
                else:
                    rows.append(row | {"factors": values, "factor_valid_pixel_count": valid_count})
                progress(0.1 + (index + 1) / len(samples["rows"]) * 0.15, "提取独立样本因子")
        train_metrics = validation_metrics = None
        grouping_crs = ""
        if snapshot["reuse_model"]:
            model = RasterRegressionModel.model_validate(snapshot["reuse_model"])
            for factor, expected in zip(factors, model.factor_semantics, strict=True):
                if factor["dataset_id"] == expected["dataset_id"] and factor["sha256"] != expected.get("sha256"):
                    raise UserError("原模型的因子文件已变化，请重新训练", "model_factor_changed", 409)
            if rows:
                grouping_crs = assign_groups(rows, request, grouping_crs=model.grouping_crs)
                if any(row["group"] in model.training_groups or position_key(row) in model.training_positions for row in rows):
                    raise UserError("外部验证样本与模型训练样本重合", "sample_group_leakage")
                x = np.array([row["factors"] for row in rows])
                prediction = x @ np.array(model.coefficients) + model.intercept
                validation_metrics = metrics(np.array([row["response"] for row in rows]), prediction)
                for row in rows:
                    row["split"] = "external"
            else:
                prediction = np.array([])
        else:
            if not rows:
                raise UserError("因子取样后没有有效训练样本", "valid_samples_required")
            model, train_metrics, validation_metrics, prediction, notices, grouping_crs = fit(
                rows, factors, request, samples, digest(samples))
            warnings.extend(notices)
        if request.reuse_model_id and samples and samples["unit"] != model.response_unit:
            raise UserError("外部验证样本单位与模型不一致", "response_unit_mismatch")
        residuals = []
        for row, predicted in zip(rows, prediction, strict=True):
            residuals.append({"id": row["id"], "plot_code": row["plot_code"],
                "group": row["group"], "split": row["split"], "actual": row["response"],
                "predicted": float(predicted), "residual": float(row["response"] - predicted),
                "longitude": row["longitude"], "latitude": row["latitude"], "factors": row["factors"]})
        working = staging / "prediction.tif"
        profile = {"driver": "GTiff", "height": reference.height, "width": reference.width,
            "count": 1, "dtype": "float32", "crs": reference.crs,
            "transform": reference.transform, "nodata": float(np.finfo("float32").min), "tiled": True,
            "blockxsize": 512, "blockysize": 512, "compress": "deflate", "BIGTIFF": "IF_SAFER"}
        total = max(1, ((reference.width + 511) // 512) * ((reference.height + 511) // 512))
        pixel_count = outside_count = 0
        coefficients = np.array(model.coefficients)
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(working, "w", **profile) as destination:
            destination.set_band_description(1, model.response_name)
            destination.set_band_unit(1, model.response_unit)
            destination.update_tags(response_unit=model.response_unit,
                validation="group_holdout" if not request.reuse_model_id else "reused_model",
                model_id=job_id, sampling="plot_mean_on_prediction_grid" if samples and
                samples["source"]["kind"] == "measurement" else "nearest_prediction_grid_pixel")
            for index, window in enumerate(windows(reference.width, reference.height)):
                layers = [factor_values(source, factor["band"], factor["semantics"], window)
                          for source, factor in zip(aligned, factors, strict=True)]
                valid = np.logical_and.reduce([layer[1] for layer in layers])
                valid &= reference.dataset_mask(window=window) > 0
                values = np.stack([layer[0] for layer in layers], axis=0)
                predicted = np.einsum("i,ijk->jk", coefficients, values) + model.intercept
                valid &= np.isfinite(predicted) & (np.abs(predicted) < np.finfo("float32").max)
                outside = np.any((values < np.array(model.train_min)[:, None, None]) |
                                 (values > np.array(model.train_max)[:, None, None]), axis=0)
                pixel_count += int(valid.sum())
                outside_count += int((outside & valid).sum())
                destination.write(np.where(valid, predicted, profile["nodata"]).astype("float32"), 1, window=window)
                destination.write_mask((valid.astype("uint8") * 255), window=window)
                progress(0.3 + (index + 1) / total * 0.5, "生成完整预测栅格")
        if not pixel_count:
            raise UserError("因子没有共同有效覆盖范围，未生成预测", "prediction_empty")
        if outside_count:
            warnings.append(f"{outside_count} 个预测像元超出训练因子范围，属于域外外推")
        imported = import_data(root, {"path": str(working), "kind": "raster", "_job_id": job_id},
            lambda value, message: progress(0.8 + value * 0.15, message))
        dataset = imported["dataset"]
        dataset.update(name=request.title + " · " + model.response_name,
                       observation_id=request.observation_id, role="derived")
        dataset["meta"] |= {"data_role": "regression_prediction",
            "bands": [{"index": 1, "name": model.response_name, "role": "regression_prediction", "unit": model.response_unit}],
            "provenance": {"job_id": job_id, "source_model_id": request.reuse_model_id,
                "factor_dataset_ids": [factor["dataset_id"] for factor in factors],
                "sample_snapshot_sha256": model.sample_snapshot_sha256,
                "model_sha256": digest(model.model_dump()),
                "validation": validation_metrics.model_dump() if validation_metrics else None,
                "extrapolation_pixel_count": outside_count}}
        result["datasets"].append(dataset)
        result["staged"].update(imported["staged"])
    for entry in [*factors, snapshot["grid"]]:
        if signature(inside(root, entry["path_rel"])) != entry["file_signature"]:
            raise UserError("因子在计算期间发生变化", "regression_input_changed", 409)
    snapshot["grouping_crs"] = grouping_crs
    snapshot["excluded_samples"] = excluded
    snapshot["sampled_rows"] = rows
    snapshot["sampling_definition"] = "Bilinear alignment to prediction grid; GDAL band scale/offset; polygon pixel-center mean or nearest point pixel; intersection of valid factor masks"
    environment = {"python": platform.python_version(), "numpy": np.__version__,
                   "rasterio": rasterio.__version__, "gdal": rasterio.__gdal_version__}
    files = []
    for name, data in [("inputs.json", snapshot), ("model.json", model.model_dump())]:
        path = staging / name
        path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        relative = f"results/raster-regression/{job_id}/{name}"
        result["staged"][path.relative_to(root).as_posix()] = relative
        files.append(relative)
    residual_path = staging / "residuals.geojson"
    residual_path.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": point["id"], "geometry": {"type": "Point", "coordinates":
        [point["longitude"], point["latitude"]]}, "properties": point} for point in residuals]},
        ensure_ascii=False, allow_nan=False), encoding="utf-8")
    csv_path = staging / "residuals.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "plot_code", "group", "split", "actual", "predicted", "residual", "longitude", "latitude", "factors"])
        writer.writeheader()
        writer.writerows(residuals)
    for path in [residual_path, csv_path]:
        relative = f"results/raster-regression/{job_id}/{path.name}"
        result["staged"][path.relative_to(root).as_posix()] = relative
        files.append(relative)
    view = RasterRegressionView(id="raster-regression:" + job_id, job_id=job_id,
        observation_id=request.observation_id, title=request.title, created_at=now(), request=request,
        model=model, train_metrics=train_metrics, validation_metrics=validation_metrics, points=residuals,
        sample_count=len(rows), excluded_count=len(excluded), prediction_pixel_count=pixel_count,
        extrapolation_pixel_count=outside_count, warnings=warnings, input_snapshot=snapshot,
        environment=environment, dataset_id=dataset["id"], files=files)
    view_path = staging / "regression.json"
    view_path.write_text(view.model_dump_json(indent=2), encoding="utf-8")
    relative = f"results/raster-regression/{job_id}/regression.json"
    result["staged"][view_path.relative_to(root).as_posix()] = relative
    files.append(relative)
    result |= {"raster_regression": view.model_copy(update={"files": files}).model_dump(),
               "regression_id": view.id, "files": files}
    progress(0.99, "保存模型与独立验证证据")
    return result
