from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PointCloudRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    observation_id: str
    dataset_id: str
    coordinate_unit: Literal["m", "cm", "mm"]
    unit_source: str = Field(default="user_declared", min_length=1, max_length=1000)
    plot_id: str | None = None
    association_source: Literal["user_confirmed"] | None = None
    bounds: list[float] | None = Field(default=None, min_length=6, max_length=6)
    voxel_size_mm: float = Field(default=3, gt=0, le=10000)
    cluster_eps_mm: float = Field(default=15, gt=0, le=10000)
    connection_radius_mm: float = Field(default=20, gt=0, le=10000)
    width_radius_mm: float = Field(default=15, gt=0, le=10000)
    top_z_ratio: float = Field(default=0.3, gt=0, le=1)
    contraction_iterations: int = Field(default=20, ge=0, le=100)
    contraction_factor: float = Field(default=0.5, gt=0, le=0.75)
    neighbors: int = Field(default=8, ge=2, le=32)
    target_points: int = Field(default=20000, ge=100, le=50000)
    min_component_points: int = Field(default=20, ge=5, le=1000)
    max_leaves: int | None = Field(default=None, ge=1, le=200)
    title: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def valid_bounds(self):
        if self.bounds and any(self.bounds[i] >= self.bounds[i + 3] for i in range(3)):
            raise ValueError("点云范围的最小值须小于最大值")
        return self


class LeafCandidate(BaseModel):
    id: str
    component: int
    length_arc_mm: float
    length_straight_mm: float
    width_mm: float | None
    angle_vertical_deg: float | None
    path: list[list[float]]
    width_samples: list[float]
    qc: list[str]


class PointCloudInputView(BaseModel):
    dataset_id: str
    observation_id: str
    name: str
    format: str
    size_bytes: int
    point_count: int | None
    bounds: list[float] | None
    crs: str | None
    coordinate_unit: Literal["m", "cm", "mm"] | None
    unit_evidence: str
    sample_point_count: int = 0
    sample_only: bool = False
    warnings: list[str] = Field(default_factory=list)


class PointCloudResult(BaseModel):
    id: str
    job_id: str
    observation_id: str
    dataset_id: str
    plot_id: str | None
    plot_code: str | None
    created_at: str
    method_version: str
    input_sha256: str
    coordinate_unit: str
    scale_to_m: float
    unit_source: str
    request: PointCloudRequest
    source_point_count: int
    roi_point_count: int
    processed_point_count: int
    component_count: int
    leaf_count: int
    average_length_arc_mm: float | None
    average_length_straight_mm: float | None
    average_width_mm: float | None
    average_angle_vertical_deg: float | None
    leaves: list[LeafCandidate]
    warnings: list[str]
    diagnostics: dict
    files: list[str]
