from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class RasterFactor(StrictModel):
    dataset_id: str
    band: int = Field(default=1, ge=1, le=256)
    name: str = Field(default="", max_length=80)


class RegressionSamples(StrictModel):
    kind: Literal["measurement", "field_book", "vector", "table", "csv"]
    dataset_id: str | None = None
    csv_path: str | None = None
    trait: str | None = None
    measurement_job_id: str | None = None
    field_book_id: str | None = None
    tolerance_days: int | None = Field(default=None, ge=0, le=365)
    response_field: str = Field(default="", max_length=80)
    x_field: str = Field(default="x", max_length=80)
    y_field: str = Field(default="y", max_length=80)
    crs: str = Field(default="", max_length=512)
    group_field: str = Field(default="", max_length=80)
    split_field: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def validate_source(self):
        if self.kind == "measurement" and not self.trait:
            raise ValueError("请选择响应指标")
        if self.kind in {"vector", "table"} and not self.dataset_id:
            raise ValueError("请选择样本数据集")
        if self.kind == "csv" and not self.csv_path:
            raise ValueError("请选择 CSV 样本文件")
        if self.kind == "field_book" and not self.field_book_id:
            raise ValueError("请选择已保存的田间实测表")
        if self.kind != "measurement" and not self.response_field:
            raise ValueError("请选择响应值字段")
        if self.kind in {"table", "csv"} and (not self.crs or not self.x_field or not self.y_field):
            raise ValueError("表格样本须声明坐标字段和坐标系")
        return self


class RasterRegressionRequest(StrictModel):
    observation_id: str
    factors: list[RasterFactor] = Field(min_length=1, max_length=12)
    samples: RegressionSamples | None = None
    method: Literal["linear", "ridge"] = "linear"
    ridge_alpha: float = Field(default=1, gt=0, le=1e9)
    split_mode: Literal["group_holdout", "explicit_holdout"] = "group_holdout"
    grouping: Literal["plot", "spatial", "source"] = "plot"
    validation_fraction: float = Field(default=0.25, ge=0.1, le=0.5)
    seed: int = Field(default=42, ge=0, le=2147483647)
    spatial_block_size_m: float = Field(default=20, gt=0, le=100000)
    prediction_grid_dataset_id: str | None = None
    response_unit: str = Field(default="", max_length=40)
    title: str = Field(default="栅格回归", max_length=120)
    reuse_model_id: str | None = None

    @model_validator(mode="after")
    def validate_request(self):
        if self.samples and self.samples.kind == "field_book" and self.split_mode != "group_holdout":
            raise ValueError("田间实测须按试验小区分组验证")
        if self.samples and self.samples.kind == "field_book" and self.grouping != "plot":
            raise ValueError("田间实测须使用试验小区身份分组")
        if not self.samples and not self.reuse_model_id:
            raise ValueError("请选择训练样本或已保存模型")
        identities = [(item.dataset_id, item.band) for item in self.factors]
        if len(set(identities)) != len(identities):
            raise ValueError("因子栅格及波段不能重复")
        if self.samples and self.split_mode == "explicit_holdout" and not self.samples.split_field:
            raise ValueError("独立验证须声明训练 / 验证划分字段")
        if (self.samples and self.samples.kind not in {"measurement", "field_book"}
                and self.grouping == "plot" and not self.samples.group_field):
            raise ValueError("点样本须声明小区分组字段，或选择空间分组")
        if self.samples and self.grouping == "source" and not self.samples.group_field:
            raise ValueError("请选择样本分组字段")
        return self


class RegressionMetrics(StrictModel):
    n: int
    r2: float | None
    rmse: float
    mae: float
    bias: float


class RasterRegressionPoint(StrictModel):
    id: str
    plot_code: str = ""
    group: str
    split: Literal["train", "validation", "external"]
    actual: float
    predicted: float
    residual: float
    longitude: float
    latitude: float
    factors: list[float]


class RasterRegressionModel(StrictModel):
    version: str = "1.0.0"
    method: Literal["linear", "ridge"]
    ridge_alpha: float
    feature_names: list[str]
    factor_units: list[str]
    factor_semantics: list[dict[str, Any]] = Field(default_factory=list)
    coefficients: list[float]
    intercept: float
    train_min: list[float]
    train_max: list[float]
    response_name: str
    response_unit: str
    sample_snapshot_sha256: str
    source_model_id: str | None = None
    training_groups: list[str] = Field(default_factory=list)
    training_positions: list[str] = Field(default_factory=list)
    grouping: Literal["plot", "spatial", "source"] | None = None
    grouping_crs: str = ""
    spatial_block_size_m: float = 20


class RasterRegressionView(StrictModel):
    id: str
    job_id: str
    observation_id: str
    title: str
    created_at: str
    request: RasterRegressionRequest
    model: RasterRegressionModel
    train_metrics: RegressionMetrics | None
    validation_metrics: RegressionMetrics | None
    points: list[RasterRegressionPoint]
    sample_count: int
    excluded_count: int
    prediction_pixel_count: int
    extrapolation_pixel_count: int
    warnings: list[str]
    input_snapshot: dict[str, Any]
    environment: dict[str, str]
    dataset_id: str
    files: list[str]
