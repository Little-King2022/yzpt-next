from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

LegacyAlgorithm = Literal["tiller_count", "disease_detection", "insect_detection",
                          "phenology_stage", "growth_stage", "lodging"]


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
    name: str = Field(default="", max_length=120)

    @field_validator("plot_ids")
    @classmethod
    def unique_plots(cls, value):
        if value is not None and (not value or len(value) != len(set(value))):
            raise ValueError("小区列表不能为空或包含重复项")
        return value


class LegacyAlgorithmView(BaseModel):
    id: LegacyAlgorithm
    name: str
    task: str
    model_id: str | None
    output_kind: Literal["detection", "classification", "heuristic_mask"]
    unit: str
    available: bool
    classes: list[str]
    scientific_status: str = "agricultural_accuracy_unverified"
