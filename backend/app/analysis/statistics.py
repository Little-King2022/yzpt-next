from __future__ import annotations

import ast
import math
from collections import defaultdict
from itertools import combinations

import numpy as np

from ..core import UserError
from ..plot_dependencies import same_measurement_geometry
from .schemas import AnalysisRequest, AnalysisResult

EXCLUDED_QC = {
    "low_pixel_count", "high_invalid_fraction", "outside_raster",
    "no_valid_pixels", "empty_pixel_footprint", "negative_plot_height",
}


def analysis_trait(row: dict) -> str:
    return row.get("analysis_trait", row["trait"])


def _method_warnings(rows: list[dict], traits: list[str]) -> list[str]:
    warnings = []
    for key in traits:
        subset = [row for row in rows if analysis_trait(row) == key]
        trait = subset[0]["trait"]
        versions = {row.get("algorithm_version") for row in subset}
        if len(versions) > 1:
            warnings.append(f"指标 {trait} 使用不同算法版本，跨作业数值的可比性尚未确认")
        if None in versions:
            warnings.append(f"指标 {trait} 的部分来源缺少算法版本记录")
        keys = {"min_valid_pixels": "最低有效像元数"}
        if trait in {"coverage", "exg", "vari"}:
            keys["shadow_threshold"] = "阴影阈值"
        if trait == "coverage":
            keys["threshold"] = "ExG植被阈值"
        if trait == "zonal_stats":
            keys["zonal_band"] = "统计波段"
            warnings.append("栅格分区统计的 source 单位不证明波段具有相同物理量，跨数据集比较须核对源数据单位和标定")
        if trait == "band_math":
            try:
                formulas = {ast.dump(ast.parse(row.get("params", {}).get("expression", "").strip(),
                                               mode="eval"), include_attributes=False)
                            for row in subset}
            except (SyntaxError, ValueError) as error:
                raise UserError("自定义指标缺少可追溯的有效公式", "measurement_formula_missing") from error
            if len(formulas) != 1:
                raise UserError("所选自定义指标使用不同公式，不能按同一指标合并分析；请选择同一公式的解析作业",
                                "measurement_formula_mismatch", 409)
            sources = {row.get("params", {}).get("formula_source", "").strip() for row in subset}
            if len(sources) > 1:
                warnings.append("自定义指标的公式来源或标定依据不同，方法适用性须分别核对")
            if "" in sources:
                warnings.append("自定义指标未完整提供公式来源或标定依据，数值计算结果不能替代农学有效性验证")
            warnings.append("自定义公式按数字波段计算；跨影像比较须核对波段顺序、物理单位和传感器标定")
        if trait == "panicle_count":
            keys |= {"detection_confidence": "检测置信度阈值", "detection_iou": "检测重叠阈值"}
            models = {(row.get("model") or {}).get("sha256") for row in subset}
            if len(models) > 1:
                warnings.append("穗数检测使用不同模型校验值，模型变化可能影响计数，不能只解释为生物学差异")
            if None in models:
                warnings.append("部分穗数测量缺少检测模型校验值")
            warnings.append("穗数为模型检测计数，农业准确率尚需人工真值验证")
        defaults = {"min_valid_pixels": 10, "shadow_threshold": 0, "threshold": 0, "zonal_band": 1}
        defaults |= {"detection_confidence": 0.1, "detection_iou": 0.5}
        for key, label in keys.items():
            values = {row.get("params", {}).get(key, defaults[key]) for row in subset}
            if len(values) > 1:
                text = "、".join(str(value) for value in sorted(values))
                warnings.append(f"指标 {trait} 的{label}不同（{text}），本次保留来源方法差异，不能解释为纯粹的生长或品种差异")
        mappings = {tuple(sorted(row.get("params", {}).get("band_map", {}).items()))
                    for row in subset}
        if len(mappings) > 1:
            warnings.append(f"指标 {trait} 的源波段映射不同，须核对传感器波段语义和辐射一致性")
    samples = defaultdict(list)
    for row in rows:
        samples[(row["observation_id"], row["plot_code"])].append(row)
    different_sources = different_masks = False
    for subset in samples.values():
        signatures = {row["input_sha256"] for row in subset if row.get("input_sha256")}
        different_sources |= len(signatures) > 1
        rgb = [row for row in subset if row["trait"] in {"coverage", "exg", "vari"}]
        masks = {row.get("params", {}).get("shadow_threshold", 0) for row in rgb}
        different_masks |= len(masks) > 1
    if different_sources:
        warnings.append("同一观测的部分小区指标来自不同影像，已按小区配对；源影像的配准和采集时点未由本次统计验证")
    if different_masks:
        warnings.append("同一小区的RGB指标采用不同阴影阈值，有效像元总体不同")
    return warnings


def selected_traits(request: AnalysisRequest) -> list[str]:
    return list(dict.fromkeys(
        request.traits + ([request.target] if request.target else [])
        + request.predictors + [item.trait for item in request.filters]
    ))


def _group(properties: dict, field: str) -> str:
    value = properties.get(field)
    return str(value) if value is not None and str(value).strip() else "未分组"


def _matrix(rows: list[dict], traits: list[str]) -> list[dict]:
    plots = {}
    seen = set()
    for row in rows:
        trait = analysis_trait(row)
        if trait not in traits:
            continue
        key = (row["observation_id"], row["plot_id"])
        marker = (*key, trait)
        if marker in seen:
            raise UserError("同一小区存在重复指标，请明确选择一次解析作业", "duplicate_measurement")
        seen.add(marker)
        plot = plots.setdefault(key, {
            "plot_id": row["plot_id"], "plot_code": row.get("analysis_plot_code", row["plot_code"]),
            "trial_plot_uid": row.get("trial_plot_uid"),
            "observation_id": row["observation_id"], "experiment_id": row["experiment_id"],
            "date": row.get("observed_at", "")[:10],
            "properties": row.get("analysis_properties", row.get("plot_properties", {})), "values": {},
            "plot_revision": row.get("plot_revision"),
            "geometry_sha256": row.get("geometry_sha256"),
            "geometry_version": row.get("geometry_version"),
            "contains_current_values": False,
        })
        included = row.get("analysis_included", not EXCLUDED_QC.intersection(row.get("qc", [])))
        if plot["plot_id"] != row["plot_id"] or (
            plot["contains_current_values"] and included and not same_measurement_geometry(plot, row)
        ):
            raise UserError("同一观测的小区指标引用不同几何版本，不能配对；请使用同一小区版本重新解析",
                            "measurement_geometry_mismatch", 409)
        if included and not plot["contains_current_values"]:
            for field in ("plot_revision", "geometry_sha256", "geometry_version"):
                plot[field] = row.get(field)
            plot["contains_current_values"] = True
        if row.get("analysis_properties"):
            plot["properties"] = row["analysis_properties"]
        value = row.get("value", row.get("mean"))
        plot["values"][trait] = (
            float(value) if value is not None and math.isfinite(value)
            and included else None
        )
    return sorted(plots.values(), key=lambda row: (row["date"], row["observation_id"], row["plot_code"]))


def _complete(plots: list[dict], traits: list[str]) -> list[dict]:
    return [plot for plot in plots if all(plot["values"].get(trait) is not None for trait in traits)]


def _q(y: np.ndarray, labels: np.ndarray) -> float | None:
    denominator = float(np.sum((y - y.mean()) ** 2))
    if denominator <= 0:
        return None
    within = 0.0
    for label in np.unique(labels):
        subset = y[labels == label]
        within += float(np.sum((subset - subset.mean()) ** 2))
    return max(0.0, min(1.0, 1 - within / denominator))


def calculate(request: AnalysisRequest, rows: list[dict], observations: list[dict]) -> AnalysisResult:
    traits = selected_traits(request)
    units = {}
    for trait in traits:
        available = {row.get("unit", "") for row in rows if analysis_trait(row) == trait}
        if not available:
            raise UserError(f"所选观测没有指标：{trait}", "measurement_missing")
        if len(available) > 1:
            raise UserError(f"指标单位不一致：{trait}", "measurement_unit_mismatch")
        units[trait] = next(iter(available))
    plots = _matrix(rows, traits)
    if not plots:
        raise UserError("没有可分析的小区测量结果", "measurement_missing")
    result = AnalysisResult(traits=traits, units=units)
    result.warnings.extend(_method_warnings(rows, traits))
    excluded_qc = sum(bool(EXCLUDED_QC.intersection(row.get("qc", []))) for row in rows)
    if excluded_qc:
        result.warnings.append(f"{excluded_qc} 条测量带有默认排除的质量标记，具体标记和复核决定见输入快照")
    if any(row.get("qc") for row in rows):
        result.warnings.append("来源测量包含质量标记，须结合解析结果复核")
    revisions = {row["id"]: row.get("plot_revision") for row in observations}
    if any("stale_geometry" in row.get("qc", []) or (
        not row.get("geometry_version") and row.get("plot_revision") != revisions.get(row["observation_id"])
    ) for row in rows):
        result.warnings.append("部分测量引用历史小区几何版本")
    physical_keys = [(row["experiment_id"], row.get("trial_plot_uid") or row["plot_code"]) for row in plots]
    geometries = defaultdict(set)
    for row in rows:
        if row.get("geometry_sha256"):
            geometries[(row["experiment_id"], row["plot_code"])].add(row["geometry_sha256"])
    if any(len(values) > 1 for values in geometries.values()):
        result.warnings.append("跨观测同编码小区的几何存在差异；本次按实验和编码对齐，未验证空间同一性")
    if request.kind in {"correlation", "regression", "geodetector"} and len(set(physical_keys)) < len(physical_keys):
        result.warnings.append("同一物理小区包含多次观测，样本存在重复测量；显著性不能按独立样本解释")

    if request.kind == "correlation":
        from scipy.stats import pearsonr, spearmanr

        for x in traits:
            for y in traits:
                paired = _complete(plots, [x, y])
                n = len(paired)
                r = p = None
                if n >= 3:
                    left = np.asarray([row["values"][x] for row in paired])
                    right = np.asarray([row["values"][y] for row in paired])
                    if np.ptp(left) > 0 and np.ptp(right) > 0:
                        statistic = (pearsonr if request.method == "pearson" else spearmanr)(left, right)
                        r, p = float(statistic.statistic), float(statistic.pvalue)
                result.cells.append({"x": x, "y": y, "r": r, "p": p, "n": n})
        result.n = len(plots)
        result.excluded_count = len(plots) - len(_complete(plots, traits))
        result.warnings.append("按指标对排除缺失值；少于3对或常量指标不计算相关与p值；p值未经多重比较校正")
        if request.method == "spearman":
            result.warnings.append("Spearman p值采用渐近近似，小样本须审慎解释")

    elif request.kind == "regression":
        valid = _complete(plots, traits)
        n, p = len(valid), len(request.predictors)
        if n <= p + 1:
            raise UserError("完整样本数量须大于自变量数量加一", "insufficient_samples")
        x = np.asarray([[row["values"][trait] for trait in request.predictors] for row in valid])
        y = np.asarray([row["values"][request.target] for row in valid])
        design = np.column_stack([np.ones(n), x])
        if request.method == "linear":
            coefficients, _, rank, _ = np.linalg.lstsq(design, y, rcond=None)
            if rank != design.shape[1]:
                raise UserError("自变量共线或为常量，请调整指标或改用岭回归", "singular_regression")
        else:
            # Standardization makes alpha independent of predictor display units.
            center, scale = x.mean(axis=0), x.std(axis=0)
            if np.any(scale == 0):
                raise UserError("自变量含常量指标", "constant_predictor")
            normalized = (x - center) / scale
            beta = np.linalg.solve(
                normalized.T @ normalized + np.eye(p) * request.ridge_alpha,
                normalized.T @ (y - y.mean()),
            ) / scale
            coefficients = np.r_[y.mean() - center @ beta, beta]
        prediction = design @ coefficients
        residual = y - prediction
        total = float(np.sum((y - y.mean()) ** 2))
        result.intercept = float(coefficients[0])
        result.coefficients = [
            {"trait": trait, "coefficient": float(value)}
            for trait, value in zip(request.predictors, coefficients[1:], strict=True)
        ]
        result.r2 = 1 - float(np.sum(residual ** 2)) / total if total > 0 else None
        result.rmse = float(np.sqrt(np.mean(residual ** 2)))
        result.n, result.excluded_count, result.validation = n, len(plots) - n, "in_sample"
        result.points = [
            {"plot_id": row["plot_id"], "plot_code": row["plot_code"],
             "observation_id": row["observation_id"], "actual": float(y[index]),
             "predicted": float(prediction[index]), "residual": float(residual[index]),
             "x": float(x[index, 0]) if p == 1 else None}
            for index, row in enumerate(valid)
        ]
        result.warnings.append("R²和RMSE为拟合样本内指标，不代表独立测试精度或因果关系")

    elif request.kind == "trend":
        trait = traits[0]
        groups = defaultdict(list)
        series = defaultdict(list)
        codes = {}
        for row in plots:
            value = row["values"].get(trait)
            physical = (row["experiment_id"], row.get("trial_plot_uid") or row["plot_code"])
            codes.setdefault(physical, row["plot_code"])
            series[physical].append({
                "date": row["date"], "observation_id": row["observation_id"], "value": value,
            })
            if value is not None:
                groups[(row["observation_id"], row["date"], _group(row["properties"], request.group_by))].append(value)
        result.trend_points = [
            {"observation_id": key[0], "date": key[1], "group": key[2],
             "mean": float(np.mean(values)), "std": float(np.std(values)), "n": len(values)}
            for key, values in groups.items()
        ]
        result.series = [
            {"experiment_id": key[0], "plot_code": codes[key], "values": values}
            for key, values in series.items()
        ]
        dates = [(row["experiment_id"], row.get("observed_at", "")[:10]) for row in observations]
        if len(set(dates)) < len(dates):
            result.warnings.append("同一实验同日存在多个观测，已分别保留，未按日期合并")
        result.n = sum(point["n"] for point in result.trend_points)
        result.excluded_count = len(plots) - result.n

    elif request.kind == "distribution":
        trait = traits[0]
        groups = defaultdict(list)
        for row in plots:
            groups[_group(row["properties"], request.group_by)].append(row["values"].get(trait))
        for group, values in groups.items():
            valid = [value for value in values if value is not None]
            result.groups.append({
                "label": group, "count": len(values),
                "mean": float(np.mean(valid)) if valid else None,
                "std": float(np.std(valid)) if valid else None,
                "minimum": min(valid) if valid else None, "maximum": max(valid) if valid else None,
            })
        result.n = len(plots)
        result.excluded_count = sum(row["values"].get(trait) is None for row in plots)

    elif request.kind == "screen":
        valid = _complete(plots, [item.trait for item in request.filters])
        selected = [row for row in valid if all(
            (item.minimum is None or row["values"][item.trait] >= item.minimum)
            and (item.maximum is None or row["values"][item.trait] <= item.maximum)
            for item in request.filters
        )]
        result.selected = [{key: row[key] for key in ("plot_id", "plot_code", "observation_id", "values")} for row in selected]
        result.evaluated_count = len(valid)
        result.excluded_count = len(plots) - len(valid)
        result.n = len(selected)

    elif request.kind == "geodetector":
        valid = _complete(plots, traits)
        if len(valid) < 4:
            raise UserError("地理探测器至少需要4个完整样本", "insufficient_samples")
        y = np.asarray([row["values"][request.target] for row in valid])
        strata = {}
        for trait in request.predictors:
            x = np.asarray([row["values"][trait] for row in valid])
            boundaries = np.unique(np.quantile(x, np.linspace(0, 1, request.strata_bins + 1)))[1:-1]
            labels = np.digitize(x, boundaries, right=True)
            strata[trait] = labels
            result.factors.append({
                "factor": trait, "q": _q(y, labels), "n": len(valid),
                "strata_count": len(np.unique(labels)), "boundaries": boundaries.tolist(),
            })
        for a, b in combinations(request.predictors, 2):
            labels = strata[a] * (request.strata_bins + 1) + strata[b]
            result.interactions.append({"factors": [a, b], "q": _q(y, labels), "n": len(valid)})
        result.n, result.excluded_count = len(valid), len(plots) - len(valid)
        result.warnings.append("因子按当前样本分位数分层；q为描述性解释度，未执行置换显著性检验")
    return AnalysisResult.model_validate(result.model_dump(warnings=False))
