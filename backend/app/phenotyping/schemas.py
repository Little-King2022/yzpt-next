from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AlgorithmId = Literal["coverage", "exg", "vari", "ndvi", "gndvi", "ndre", "zonal_stats", "panicle_count", "band_math", "plant_height"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class MeasurementRequest(StrictModel):
    observation_id: str
    dataset_id: str
    ground_method: Literal["fit", "dtm"] = "fit"
    dtm_dataset_id: str | None = None
    algorithms: list[AlgorithmId] = Field(default_factory=lambda: ["coverage", "exg"], min_length=1)
    plot_ids: list[str] | None = None
    band_map: dict[str, int] = Field(default_factory=dict)
    threshold: float = Field(default=0, ge=-1, le=2)
    min_valid_pixels: int = Field(default=10, ge=1)
    shadow_threshold: float = Field(default=0, ge=0)
    zonal_band: int = Field(default=1, ge=1, le=256)
    detection_model_id: str = "panicle-yolo-detect-v1"
    detection_confidence: float = Field(default=0.1, ge=0.01, le=1)
    detection_iou: float = Field(default=0.5, gt=0, le=1)
    expression: str = Field(default="", max_length=1024)
    expression_name: str = Field(default="自定义指标", min_length=1, max_length=80)
    expression_unit: str = Field(default="1", max_length=40)
    formula_source: str = Field(default="", max_length=2000)
    name: str = Field(default="", max_length=120)

    @field_validator("algorithms", "plot_ids")
    @classmethod
    def unique_values(cls, value):
        if value is not None and (not value or len(value) != len(set(value))):
            raise ValueError("列表不能为空或包含重复项")
        return value

    @field_validator("band_map")
    @classmethod
    def valid_bands(cls, value):
        if any(key not in {"red", "green", "blue", "nir", "rededge"} for key in value):
            raise ValueError("波段角色无效")
        if any(index < 1 or index > 256 for index in value.values()):
            raise ValueError("波段序号无效")
        if len(value.values()) != len(set(value.values())):
            raise ValueError("不同角色不能使用同一波段")
        return value


class AlgorithmView(StrictModel):
    id: AlgorithmId
    name: str
    version: str
    required_bands: list[str]
    unit: str
    formula: str
    available: bool = True


class ClassProbability(BaseModel):
    class_id: int
    label: str
    probability: float = Field(ge=0, le=1)


class MeasurementView(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)
    id: str
    observation_id: str
    experiment_id: str
    observed_at: str
    growth_stage: str | None = None
    ground_method: Literal["fit", "dtm"] | None = None
    ground_dataset_name: str | None = None
    ground_rmse_m: float | None = None
    plot_id: str
    plot_code: str
    plot_properties: dict[str, Any] = Field(default_factory=dict)
    trait: str
    trait_label: str
    variable_id: str | None = None
    method_signature: str | None = None
    analysis_key: str | None = None
    unit: str
    value: float | None
    value_text: str | None = None
    class_probabilities: list[ClassProbability] = Field(default_factory=list)
    class_counts: dict[str, int] = Field(default_factory=dict)
    sample_unit: str = "pixel"
    mean: float | None
    min: float | None
    max: float | None
    std: float | None
    count: int
    valid_pixel_count: int
    vegetation_pixel_count: int | None
    qc: list[str]
    job_id: str
    algorithm_run_id: str
    algorithm_version: str
    plot_revision: int
    geometry_version: str | None = None
    sampling_geometry: dict | None = None
    sampling_crs: str | None = None
    plot_properties_version: str | None = None
    dataset_id: str
    input_sha256: str
    params: dict[str, Any]
    sampling_scope: Literal["plot", "raster"] | None = None
    model: dict[str, Any] | None = None


class RecipeSaveRequest(StrictModel):
    job_id: str
    name: str = Field(min_length=1, max_length=120)


class RecipeReplayRequest(StrictModel):
    observation_id: str
    dataset_id: str
    dtm_dataset_id: str | None = None
    plot_ids: list[str] | None = None
    band_map: dict[str, int] = Field(default_factory=dict)


class RecipeView(StrictModel):
    id: str
    name: str
    version: str
    source_job_id: str
    source_algorithm_run_id: str
    created_at: str
    params: dict[str, Any]
    required_bands: list[str]
    validation: str
    files: list[str]
    model_ref: dict[str, Any] | None = None
