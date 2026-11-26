from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LegacyAlgorithm = Literal["tiller_count", "disease_detection", "insect_detection",
                          "phenology_stage", "growth_stage", "lodging", "semantic_coverage"]


class LegacyModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    observation_id: str
    dataset_id: str
    algorithm: LegacyAlgorithm
    plot_ids: list[str] | None = None
    model_id: str | None = None
    device: Literal["auto", "cpu", "cuda:0"] = "auto"
    band_map: dict[str, int] = Field(default_factory=dict)
    confidence: float = Field(default=0.25, ge=0.01, le=1)
    iou: float = Field(default=0.5, gt=0, le=1)
    min_valid_pixels: int = Field(default=10, ge=1)
    whole_raster: bool = Field(default=False, description="语义覆盖范围为整幅影像")
    class_raster: bool = Field(default=False, description="登记语义类别栅格图层")
    tile_overlap: float = Field(default=0.25, ge=0.05, le=0.5, description="语义推理切片重叠比例")
    name: str = Field(default="", max_length=120)

    @field_validator("plot_ids")
    @classmethod
    def unique_plots(cls, value):
        if value is not None and (not value or len(value) != len(set(value))):
            raise ValueError("小区列表不能为空或包含重复项")
        return value

    @model_validator(mode="after")
    def semantic_scope(self):
        if (self.whole_raster or self.class_raster) and self.algorithm != "semantic_coverage":
            raise ValueError("整幅影像和类别栅格选项仅用于语义覆盖度")
        if self.whole_raster and self.plot_ids is not None:
            raise ValueError("整幅影像不能同时指定小区")
        return self


class LegacyAlgorithmView(BaseModel):
    id: LegacyAlgorithm
    name: str
    task: str
    model_id: str | None
    output_kind: Literal["detection", "classification", "heuristic_mask", "semantic_coverage"]
    unit: str
    available: bool
    classes: list[str]
    scientific_status: str = "agricultural_accuracy_unverified"
