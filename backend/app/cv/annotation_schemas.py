"""Shared contracts for the workshop's annotation stage."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator

Geometry = Literal["box", "polygon", "mask", "class"]
Source = Literal["human", "sam3", "model", "import"]
Review = Literal["unreviewed", "accepted", "corrected", "rejected", "flagged"]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Point = tuple[FiniteFloat, FiniteFloat]
Box = tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]
EnglishPrompt = Annotated[str, StringConstraints(min_length=1, max_length=120)]
ENGLISH_PHRASE = re.compile(r"[A-Za-z0-9][A-Za-z0-9' -]*")
IssueCode = Literal[
    "out_of_bounds",
    "invalid_polygon",
    "invalid_box",
    "tiny",
    "duplicate",
    "class_inconsistency",
    "empty",
    "model_miss",
    "model_false_positive",
    "needs_review",
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnnotationClass(Input):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    prompt: EnglishPrompt | None = Field(default=None, description="English noun phrase for SAM 3")
    alternative_prompts: list[EnglishPrompt] = Field(default_factory=list, max_length=8)
    examples: list[Annotated[str, StringConstraints(max_length=300)]] = Field(
        default_factory=list, max_length=20
    )
    target_count: int = Field(default=0, ge=0, le=10_000_000)

    @model_validator(mode="after")
    def normalize_prompts(self) -> AnnotationClass:
        def phrase(value: str) -> str | None:
            value = " ".join(value.split())
            if (len(value) <= 120 and ENGLISH_PHRASE.fullmatch(value)
                    and re.search(r"[A-Za-z]", value)):
                return value
            return None

        if self.prompt is None:
            self.prompt = phrase(self.description)
        else:
            self.prompt = phrase(self.prompt)
            if self.prompt is None:
                raise ValueError("SAM 3 主提示必须是英文名词短语")

        seen = {self.prompt.casefold()} if self.prompt is not None else set()
        alternatives = []
        for value in self.alternative_prompts:
            normalized = phrase(value)
            if normalized is None:
                raise ValueError("SAM 3 备选提示必须是英文名词短语")
            if normalized.casefold() not in seen:
                alternatives.append(normalized)
                seen.add(normalized.casefold())
        self.alternative_prompts = alternatives
        return self


class AnnotationSpec(Input):
    classes: list[AnnotationClass] = Field(min_length=1, max_length=200)
    geometry: Geometry
    tile_size: int | None = Field(default=None, ge=32, le=16384)
    gsd: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, description="Metres per pixel"
    )

    @model_validator(mode="after")
    def unique_classes(self) -> AnnotationSpec:
        names = [item.name.strip() for item in self.classes]
        if any(not name for name in names) or len(set(names)) != len(names):
            raise ValueError("类别名称不能为空或重复")
        for item, name in zip(self.classes, names, strict=True):
            item.name = name
        return self


class AnnotationSpecView(AnnotationSpec):
    id: str
    task_id: str
    updated_at: str


class SamplingRequest(Input):
    limit: int = Field(default=24, ge=1, le=500)
    group_key: str = Field(default="group", min_length=1, max_length=40)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)


class AnnotationSample(BaseModel):
    id: str
    file: str
    width: int
    height: int
    group: str


class AnnotationSampleList(BaseModel):
    strategy: str
    group_key: str
    samples: list[AnnotationSample]


class AnnotationRevision(BaseModel):
    revision: int
    parent_revision: int | None = None
    parent_sha256: str | None = None
    sha256: str
    source: Source
    operation: str = "import"
    object_count: int
    issue_count: int = 0
    created_at: str
    job_id: str | None = None


class AnnotationHistory(BaseModel):
    current_revision: int
    accepted_revision: int | None = None
    revisions: list[AnnotationRevision]


class AnnotationObject(BaseModel):
    id: str
    class_id: int
    bbox: Box | None = None
    polygon: list[Point] | None = None
    source: Source
    review: Review
    score: float | None = None
    has_mask: bool = False
    mask_url: str | None = None


class AnnotationIssue(BaseModel):
    code: IssueCode
    image_id: str
    file: str | None = None
    object_ids: list[str] = Field(default_factory=list)
    class_id: int | None = None
    bbox: Box | None = None
    score: float | None = None


class AnnotationImage(BaseModel):
    image: AnnotationSample
    revision: int
    classes: list[str]
    objects: list[AnnotationObject]
    issues: list[AnnotationIssue]
    reviewed_empty: bool = False
    image_url: str


class AnnotationEdit(Input):
    id: Identifier | None = None
    review: Literal["accepted", "corrected", "rejected"]
    class_id: int | None = Field(default=None, ge=0)
    bbox: Box | None = None
    polygon: list[Point] | None = Field(default=None, min_length=3, max_length=12000)


class AnnotationSave(Input):
    base_revision: int = Field(ge=1)
    image_id: Identifier
    expected_classes: list[str] | None = Field(default=None, max_length=200)
    edits: list[AnnotationEdit] = Field(default_factory=list, max_length=4000)
    reviewed_empty: bool = False
    acknowledge_predictions: bool = False


class AnnotationQueue(BaseModel):
    revision: int
    total: int
    counts: dict[str, int] = Field(default_factory=dict)
    issues: list[AnnotationIssue]


class AnnotationChange(BaseModel):
    image_id: str
    object_id: str
    fields: list[str]
    before: AnnotationObject | None = None
    after: AnnotationObject


class AnnotationDiff(BaseModel):
    revision: int
    parent_revision: int | None
    added: int
    changed: int
    rejected: int
    issues: int
    images: list[str]
    total_images: int
    changes: list[AnnotationChange]
    total_changes: int


class RevisionAcceptance(Input):
    revision: int = Field(ge=1)


class AnnotationCheckRequest(Input):
    base_revision: int = Field(ge=1)
    candidate_id: Identifier | None = None
    compare_candidate: bool = True
    duplicate_iou: float = Field(default=0.9, gt=0, le=1)
    min_area: float = Field(default=9, gt=0, allow_inf_nan=False)
    model_iou: float = Field(default=0.35, gt=0, le=1)
    model_confidence: float = Field(default=0.5, ge=0, le=1)


class SamExemplar(Input):
    image_id: Identifier
    class_id: int = Field(ge=0)
    bbox: Box
    positive: bool = True


class SamAnnotationRequest(Input):
    base_revision: int = Field(ge=1)
    mode: Literal["prelabel", "refine"] = "prelabel"
    image_ids: list[Identifier] = Field(default_factory=list, max_length=100)
    sample: SamplingRequest = Field(default_factory=SamplingRequest)
    exemplars: list[SamExemplar] = Field(default_factory=list, max_length=100)
    confidence: float = Field(default=0.5, gt=0, le=1)
    mask_threshold: float = Field(default=0.5, gt=0, lt=1)
    # Local UI confirms download and CUDA use before submitting.
    approved: bool = False
