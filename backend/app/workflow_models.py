from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .phenotyping.schemas import MeasurementRequest, StrictModel


class VersionedView(BaseModel):
    id: str
    created_at: str
    data: dict


class LayoutRequest(StrictModel):
    experiment_id: str
    reference_id: str
    observation_ids: list[str] = Field(min_length=1, max_length=100)
    links: dict[str, str] = Field(default_factory=dict)
    token: str | None = None


class TableMapping(StrictModel):
    experiment_id: str
    dataset_id: str
    columns: dict[str, str]
    token: str | None = None
    encoding: Literal["utf-8-sig", "gb18030"] = "utf-8-sig"


class ComparisonInput(StrictModel):
    observation_id: str
    dataset_id: str


class ComparisonRequest(StrictModel):
    layout_id: str
    trial_plot_uid: str
    inputs: list[ComparisonInput] = Field(min_length=2, max_length=12)


class ReviewRequest(StrictModel):
    decision: Literal["included", "excluded", "needs_review"]
    reason: str = Field(min_length=1, max_length=1000)
    purpose: Literal["analysis", "selection"] = "analysis"


class BatchRequest(StrictModel):
    experiment_id: str
    items: list[MeasurementRequest] = Field(min_length=1, max_length=100)
    recipe_id: str | None = None
    tokens: dict[str, str] = Field(default_factory=dict)


class ReadinessItem(BaseModel):
    observation_id: str
    dataset_id: str
    state: Literal["ready", "blocked", "review_required"]
    code: str | None = None
    reason: str | None = None
    expected: int = 0
    available: int = 0
    plot_revision: int | None = None
    band_map: dict[str, int] = Field(default_factory=dict)
    token: str | None = None


class ResultSetRequest(StrictModel):
    experiment_id: str
    job_ids: list[str] = Field(min_length=1, max_length=100)
    conflict: Literal["reject", "first"] = "reject"


class ResultSetObservation(StrictModel):
    id: str
    name: str | None
    count: int


class ResultSetJob(StrictModel):
    id: str
    title: str | None


class ResultSetSummary(StrictModel):
    id: str
    created_at: str
    observations: list[ResultSetObservation]
    jobs: list[ResultSetJob]
    measurement_count: int
    conflict_count: int


class AnalysisScope(StrictModel):
    workspace_id: str
    experiment_id: str
    observation_ids: list[str]
    measurement_job_ids: list[str]
    variable_ids: list[str]
    method_signatures: list[str]
    result_set_id: str | None = None
    layout_version_id: str | None = None
    assignment_version_id: str | None = None
    comparison_axis: Literal["observation", "observation_and_treatment", "growth_stage_and_treatment"] = "observation"
    quality_policy_version: str = "measurement-qc-v1"
    review_snapshot: str


class SelectionRule(StrictModel):
    trait: str
    minimum: float | None = None
    maximum: float | None = None
    direction: Literal["higher", "lower", "range"] = "range"


class SelectionRequest(StrictModel):
    observation_ids: list[str] = Field(min_length=1, max_length=100)
    measurement_job_ids: list[str] = Field(default_factory=list, max_length=100)
    result_set_id: str | None = None
    comparison_axis: Literal["observation", "growth_stage"] = "observation"
    unit: Literal["plot", "material"] = "material"
    material_ids: list[str] = Field(default_factory=list, max_length=5000)
    treatments: list[str] = Field(default_factory=list, max_length=100)
    control_material_id: str | None = None
    rules: list[SelectionRule] = Field(min_length=1, max_length=30)
    missing: Literal["review", "exclude"] = "review"
    sort_trait: str | None = None
    previous_id: str | None = None
    title: str = Field(default="", max_length=120)


class DecisionRequest(StrictModel):
    entry_id: str
    decision: Literal["candidate", "keep", "reject", "review"]
    reason: str = Field(min_length=1, max_length=1000)
    previous_id: str | None = None


class PairingRequest(StrictModel):
    field_book_id: str
    result_set_id: str
    variable_id: str
    field_variable_id: str
    tolerance_days: int = Field(default=0, ge=0, le=365)
    aggregation: Literal["mean"] = "mean"
