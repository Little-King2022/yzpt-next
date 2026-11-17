from __future__ import annotations

import math

import numpy as np
from pyproj import Transformer

from ..core import UserError
from .samples import digest
from .schemas import RasterRegressionModel, RegressionMetrics


def position_key(row: dict) -> str:
    return digest([round(row["longitude"], 10), round(row["latitude"], 10)])


def assign_groups(rows: list[dict], request, *, grouping_crs: str = "") -> str:
    if request.grouping == "spatial":
        if not grouping_crs:
            longitude = float(np.mean([row["longitude"] for row in rows]))
            latitude = float(np.mean([row["latitude"] for row in rows]))
            grouping_crs = f"+proj=aeqd +lat_0={latitude} +lon_0={longitude} +datum=WGS84 +units=m"
        transformer = Transformer.from_crs("EPSG:4326", grouping_crs, always_xy=True)
        for row in rows:
            x, y = transformer.transform(row["longitude"], row["latitude"], errcheck=True)
            row["group"] = f"spatial:{math.floor(x / request.spatial_block_size_m)}:{math.floor(y / request.spatial_block_size_m)}"
    elif any(not row["group"].strip() for row in rows):
        raise UserError("样本分组字段有空值", "sample_group_missing")
    return grouping_crs


def split_rows(rows: list[dict], request, features: int) -> tuple[np.ndarray, np.ndarray]:
    if request.split_mode == "explicit_holdout":
        aliases = {"train": "train", "training": "train", "validation": "validation",
                   "val": "validation", "test": "validation", "holdout": "validation"}
        for row in rows:
            row["split"] = aliases.get(str(row.get("split", "")).strip().lower())
            if row["split"] is None:
                raise UserError("划分字段只接受 train 或 validation", "invalid_sample_split")
        grouped = {}
        for row in rows:
            if row["group"] in grouped and grouped[row["group"]] != row["split"]:
                raise UserError("同一小区或空间分组不能同时进入训练和验证", "sample_group_leakage")
            grouped[row["group"]] = row["split"]
    else:
        groups = sorted({row["group"] for row in rows})
        if len(groups) < 3:
            raise UserError("独立分组不足，请增加样本或调整空间分组", "insufficient_sample_groups")
        generator = np.random.default_rng(request.seed)
        generator.shuffle(groups)
        count = max(1, math.ceil(len(groups) * request.validation_fraction))
        validation = set(groups[:count])
        for row in rows:
            row["split"] = "validation" if row["group"] in validation else "train"
    train = np.array([index for index, row in enumerate(rows) if row["split"] == "train"])
    validation = np.array([index for index, row in enumerate(rows) if row["split"] == "validation"])
    minimum_train = max(4, features + 2)
    if train.size < minimum_train or validation.size < 2:
        raise UserError(f"有效训练样本至少需 {minimum_train} 条，独立验证至少需 2 条", "insufficient_regression_samples")
    return train, validation


def metrics(actual: np.ndarray, predicted: np.ndarray) -> RegressionMetrics:
    residual = actual - predicted
    denominator = float(np.sum(np.square(actual - np.mean(actual))))
    return RegressionMetrics(n=int(actual.size),
        r2=1 - float(np.sum(np.square(residual))) / denominator if denominator > 1e-20 else None,
        rmse=float(np.sqrt(np.mean(np.square(residual)))),
        mae=float(np.mean(np.abs(residual))), bias=float(np.mean(predicted - actual)))


def fit(rows, factors, request, samples, snapshot_sha256):
    grouping_crs = assign_groups(rows, request)
    x = np.array([row["factors"] for row in rows], dtype="float64")
    y = np.array([row["response"] for row in rows], dtype="float64")
    train, validation = split_rows(rows, request, x.shape[1])
    training_x, training_y = x[train], y[train]
    center, spread = training_x.mean(axis=0), training_x.std(axis=0)
    if np.any(spread <= np.maximum(np.abs(center), 1) * 1e-12):
        raise UserError("训练因子存在常量，无法建立有效回归", "constant_regression_factor")
    if float(training_y.std()) <= max(abs(float(training_y.mean())), 1) * 1e-12:
        raise UserError("训练响应值为常量，无法验证回归关系", "constant_regression_response")
    standardized = (training_x - center) / spread
    rank = np.linalg.matrix_rank(standardized)
    condition = float(np.linalg.cond(standardized))
    warnings = []
    if rank < x.shape[1] or condition > 1e8:
        if request.method == "linear":
            raise UserError("训练因子共线，请减少因子或使用岭回归", "collinear_regression_factors")
        warnings.append("因子存在共线性，岭回归已正则化；系数不宜作独立因果解释")
    centered_y = training_y - training_y.mean()
    if request.method == "ridge":
        coefficients = np.linalg.solve(standardized.T @ standardized +
            request.ridge_alpha * np.eye(x.shape[1]), standardized.T @ centered_y) / spread
    else:
        coefficients = np.linalg.lstsq(standardized, centered_y, rcond=None)[0] / spread
    intercept = float(training_y.mean() - center @ coefficients)
    prediction = x @ coefficients + intercept
    model = RasterRegressionModel(method=request.method, ridge_alpha=request.ridge_alpha,
        feature_names=[factor["name"] for factor in factors],
        factor_units=[factor["semantics"]["unit"] for factor in factors],
        factor_semantics=[factor["semantics"] for factor in factors],
        coefficients=coefficients.tolist(), intercept=intercept,
        train_min=training_x.min(axis=0).tolist(), train_max=training_x.max(axis=0).tolist(),
        response_name=samples["response_name"], response_unit=samples["unit"],
        sample_snapshot_sha256=snapshot_sha256,
        training_groups=sorted({rows[index]["group"] for index in train}),
        training_positions=[position_key(rows[index]) for index in train],
        grouping=request.grouping, grouping_crs=grouping_crs,
        spatial_block_size_m=request.spatial_block_size_m)
    train_metrics = metrics(y[train], prediction[train])
    validation_metrics = metrics(y[validation], prediction[validation])
    if validation_metrics.r2 is None:
        warnings.append("验证响应值无变化，R² 不可定义；保留独立验证 RMSE 和 MAE")
    if validation.size < 20:
        warnings.append("独立验证样本少于 20 条，指标不代表稳定的跨地块泛化精度")
    return model, train_metrics, validation_metrics, prediction, warnings, grouping_crs
