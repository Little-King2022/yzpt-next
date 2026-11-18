from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TraitFilter(BaseModel):
    trait: str = Field(min_length=1, max_length=80)
    minimum: float | None = Field(default=None, allow_inf_nan=False)
    maximum: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def bounds(self):
        if self.minimum is None and self.maximum is None:
            raise ValueError("筛选条件须设置下限或上限")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("筛选下限不能大于上限")
        return self


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["correlation", "regression", "trend", "distribution", "screen", "geodetector"]
    observation_ids: list[str] = Field(min_length=1, max_length=100)
    measurement_job_ids: list[str] = Field(default_factory=list, max_length=100)
    result_set_id: str | None = None
    preflight_token: str | None = None
    traits: list[str] = Field(default_factory=list, max_length=30)
    target: str | None = None
    predictors: list[str] = Field(default_factory=list, max_length=20)
    method: Literal["pearson", "spearman", "linear", "ridge"] = "pearson"
    group_by: str = Field(default="variety", min_length=1, max_length=80)
    filters: list[TraitFilter] = Field(default_factory=list, max_length=30)
    ridge_alpha: float = Field(default=1, gt=0, le=1e9, allow_inf_nan=False)
    strata_bins: int = Field(default=5, ge=2, le=10)
    title: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def validate_kind(self):
        if self.result_set_id and self.measurement_job_ids:
            raise ValueError("成果集合和解析作业只能选择一种")
        if len(set(self.observation_ids)) != len(self.observation_ids):
            raise ValueError("观测不能重复")
        if self.kind == "correlation" and len(set(self.traits)) < 2:
            raise ValueError("相关分析至少选择两个指标")
        if self.kind in {"trend", "distribution"} and len(self.traits) != 1:
            raise ValueError("请选择一个分析指标")
        if self.kind in {"regression", "geodetector"}:
            if not self.target or not self.predictors or self.target in self.predictors:
                raise ValueError("请选择不同的因变量与自变量")
            if len(set(self.predictors)) != len(self.predictors):
                raise ValueError("自变量不能重复")
        if self.kind == "screen" and not self.filters:
            raise ValueError("请设置筛选条件")
        if self.kind == "regression" and self.method not in {"linear", "ridge"}:
            raise ValueError("回归方法须为线性或岭回归")
        if self.kind == "correlation" and self.method not in {"pearson", "spearman"}:
            raise ValueError("相关方法须为 Pearson 或 Spearman")
        return self


class CorrelationCell(BaseModel):
    x: str
    y: str
    r: float | None
    p: float | None
    n: int


class Coefficient(BaseModel):
    trait: str
    coefficient: float


class RegressionPoint(BaseModel):
    plot_id: str
    plot_code: str
    observation_id: str
    actual: float
    predicted: float
    residual: float
    x: float | None = None


class TrendPoint(BaseModel):
    observation_id: str
    date: str
    group: str
    mean: float
    std: float
    n: int


class SeriesValue(BaseModel):
    date: str
    observation_id: str
    value: float | None


class PlotSeries(BaseModel):
    experiment_id: str
    plot_code: str
    values: list[SeriesValue]


class DistributionGroup(BaseModel):
    label: str
    count: int
    mean: float | None
    std: float | None
    minimum: float | None
    maximum: float | None


class SelectedPlot(BaseModel):
    plot_id: str
    plot_code: str
    observation_id: str
    values: dict[str, float | None]


class FactorResult(BaseModel):
    factor: str
    q: float | None
    n: int
    strata_count: int
    boundaries: list[float]


class InteractionResult(BaseModel):
    factors: list[str]
    q: float | None
    n: int


class AnalysisResult(BaseModel):
    traits: list[str] = Field(default_factory=list)
    units: dict[str, str] = Field(default_factory=dict)
    trait_labels: dict[str, str] = Field(default_factory=dict)
    cells: list[CorrelationCell] = Field(default_factory=list)
    coefficients: list[Coefficient] = Field(default_factory=list)
    intercept: float | None = None
    r2: float | None = None
    rmse: float | None = None
    n: int = 0
    validation: str = ""
    points: list[RegressionPoint] = Field(default_factory=list)
    trend_points: list[TrendPoint] = Field(default_factory=list)
    series: list[PlotSeries] = Field(default_factory=list)
    groups: list[DistributionGroup] = Field(default_factory=list)
    selected: list[SelectedPlot] = Field(default_factory=list)
    evaluated_count: int = 0
    excluded_count: int = 0
    factors: list[FactorResult] = Field(default_factory=list)
    interactions: list[InteractionResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class AnalysisObservation(BaseModel):
    id: str
    name: str
    observed_at: str


class AnalysisView(BaseModel):
    id: str
    kind: str
    title: str
    job_id: str
    request: AnalysisRequest
    result: AnalysisResult
    created_at: str
    measurement_job_ids: list[str]
    measurement_ids: list[str]
    observations: list[AnalysisObservation] = Field(default_factory=list)
    snapshot_sha256: str
    files: list[str]


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis_ids: list[str] = Field(default_factory=list, max_length=30)
    selection_ids: list[str] = Field(default_factory=list, max_length=10)
    title: str = Field(default="表型分析报告", min_length=1, max_length=120)

    @model_validator(mode="after")
    def sources(self):
        if not self.analysis_ids and not self.selection_ids:
            raise ValueError("至少选择一项分析或鉴选清单")
        return self


class ReportView(BaseModel):
    id: str
    title: str
    job_id: str
    analysis_ids: list[str]
    selection_ids: list[str] = Field(default_factory=list)
    created_at: str
    files: list[str]
