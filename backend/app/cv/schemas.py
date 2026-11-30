"""Typed requests for model-workshop services; shared by REST, the CV Agent and the bridge."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .hub import HubSource
from .tasks import Applicability

LocalFormat = Literal["yolo", "coco", "mask_folder", "image_folder", "voc", "labelme", "cvat", "label_studio",
                      "unlabeled"]


class ProjectDatasetSource(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    observation_id: str = Field(min_length=1, max_length=128)
    raster_id: str = Field(min_length=1, max_length=128)
    mode: Literal["plot_crop", "orthomosaic_tiles"] = "plot_crop"
    buffer_m: float = Field(default=0, ge=0, le=1000)
    target_gsd_m: float | None = Field(default=None, gt=0, le=100)
    tile_size: int = Field(default=640, ge=32, le=4096)
    overlap: int = Field(default=128, ge=0, lt=4096)
    tile_extent: Literal["plots", "raster"] = "plots"
    class_attribute: str | None = Field(default=None, max_length=128)
    detection_run_id: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def check_grid(self) -> "ProjectDatasetSource":
        if self.mode == "orthomosaic_tiles" and self.overlap >= self.tile_size:
            raise ValueError("切片重叠必须小于切片尺寸")
        if self.mode == "orthomosaic_tiles" and (self.target_gsd_m or self.buffer_m or self.class_attribute):
            raise ValueError("缓冲、重采样和小区属性仅用于小区裁剪")
        return self


class HubDatasetSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo_id: str = Field(min_length=1, max_length=200)
    revision: str = Field(min_length=1, max_length=200)
    config: str | None = Field(default=None, min_length=1, max_length=128)
    limit: int | None = Field(default=None, ge=1, le=200000)


class SourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=128)
    path: str | None = Field(default=None, min_length=1, max_length=1000)
    project: ProjectDatasetSource | None = None
    hub: HubDatasetSource | None = None

    @model_validator(mode="after")
    def check_source(self) -> "SourceRequest":
        if bool(self.path) == bool(self.hub) or (self.hub and self.project):
            raise ValueError("请选择一个本地目录、项目目录或 Hugging Face 数据集")
        return self


class DatasetImportRequest(SourceRequest):
    name: str = Field(min_length=1, max_length=80)
    data_format: LocalFormat | Literal["auto"] = "auto"
    classes: list[str] | None = Field(default=None, max_length=200)
    group_by: Literal["image", "directory", "pattern"] = Field(
        default="image",
        description="Leakage unit for splits: image, parent directory or regex group on the relative path. "
                    "Tiles cut from one source image or plot must share a group.")
    group_pattern: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_pattern(self) -> "DatasetImportRequest":
        if self.group_by == "pattern" and not self.group_pattern:
            raise ValueError("group_pattern is required for group_by=pattern")
        return self


class DatasetInspectRequest(SourceRequest):
    for_annotation: bool = False


class DatasetSourceInspection(BaseModel):
    path: str
    detected_format: LocalFormat | Literal["plot_crop", "orthomosaic_tiles", "huggingface"]
    task_type: str
    compatible: bool
    image_count: int | None
    annotation_file_count: int
    matched_pair_count: int | None = None
    unmatched_image_count: int = 0
    unmatched_annotation_count: int = 0
    source_splits: list[str] = Field(default_factory=list)
    classes: list[str] = Field(default_factory=list)
    suggested_group_by: Literal["image", "directory", "pattern"] = "image"
    suggested_group_pattern: str | None = None
    suggested_group_count: int = 0
    source_split_leakage_groups: int = 0
    warnings: list[str] = Field(default_factory=list)
    pinned_revision: str | None = None


class ProjectChoice(BaseModel):
    id: str
    name: str


class ProjectRasterChoice(ProjectChoice):
    detection_runs: list[ProjectChoice] = Field(default_factory=list)


class ProjectObservationChoice(ProjectChoice):
    date: str | None = None
    experiment: str
    plot_count: int
    attributes: list[str]
    rasters: list[ProjectRasterChoice]


class ProjectSourceCatalog(ProjectChoice):
    observations: list[ProjectObservationChoice]


class SnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: str = Field(min_length=1, max_length=128)
    annotation_revision: int | None = Field(default=None, ge=1)
    name: str | None = Field(default=None, max_length=80)


class SplitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: str = Field(min_length=1, max_length=128)
    strategy: Literal["grouped", "source"] = "grouped"
    ratios: tuple[float, float, float] = (0.7, 0.15, 0.15)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)
    group_key: str = Field(default="group", max_length=40)


class TrainingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    split_id: str = Field(min_length=1, max_length=128)
    family: Literal["yolo", "segformer", "dinov3"] | None = Field(
        default=None,
        description="yolo for detection, instance segmentation and classification; segformer for "
                    "semantic segmentation; dinov3 for frozen classification and semantic heads. "
                    "Default follows the task type.")
    model_size: Literal["n", "s", "m", "l", "x"] = Field(
        default="n", description="YOLO26 n–x; for SegFormer n/s/m/l/x select MiT-B0/B1/B2/B3/B5")
    base_repo: str | None = Field(
        default=None, max_length=200,
        description="Hugging Face repository; default Ultralytics/YOLO26 or nvidia/mit-b* by size")
    base_file: str | None = Field(default=None, max_length=200,
                                  description="Weights file in base_repo; default follows family, size and task")
    base_revision: str | None = Field(default=None, max_length=64)
    base_source: HubSource | None = None
    epochs: int = Field(default=100, ge=1, le=2000)
    imgsz: int = Field(default=640, ge=64, le=2048)
    batch: int = Field(default=16, ge=1, le=512)
    patience: int = Field(default=50, ge=1, le=2000)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)
    workers: int = Field(default=2, ge=0, le=16)
    device: Literal["auto", "cpu", "cuda:0"] = "auto"
    hyperparameters: dict[str, float | int | bool | str] = Field(default_factory=dict, max_length=30)


ALLOWED_HYPERPARAMETERS = {
    "lr0", "lrf", "momentum", "weight_decay", "warmup_epochs", "optimizer", "cos_lr",
    "hsv_h", "hsv_s", "hsv_v", "degrees", "translate", "scale", "shear", "perspective",
    "flipud", "fliplr", "mosaic", "mixup", "copy_paste", "close_mosaic", "dropout", "freeze",
    "rect", "cache", "single_cls", "box", "cls", "dfl",
}
# SegFormer recipe: AdamW with warmup and polynomial decay, cross-entropy plus optional Dice loss,
# flip/rotate/brightness augmentation that suits nadir field imagery.
SEGFORMER_HYPERPARAMETERS = {
    "lr0", "lrf", "weight_decay", "warmup_epochs", "dice", "fliplr", "flipud", "rot90", "hsv_v", "amp",
}
SEGFORMER_BASES = {"n": "nvidia/mit-b0", "s": "nvidia/mit-b1", "m": "nvidia/mit-b2",
                   "l": "nvidia/mit-b3", "x": "nvidia/mit-b5"}


class ResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    training_run_id: str = Field(min_length=1, max_length=128)


class EvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: str = Field(min_length=1, max_length=128)
    conf: float = Field(default=0.25, gt=0, lt=1, description="Detection only")
    iou: float = Field(default=0.7, gt=0, le=1, description="Detection NMS only")
    device: Literal["auto", "cpu", "cuda:0"] = "auto"
    max_prediction_images: int = Field(default=200, ge=0, le=2000)


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = Field(
        default=None, min_length=2, max_length=54, pattern=r"^[a-z0-9][a-z0-9-]*(?:\.\d+)*$",
        description="模型基础名称，由模型库自动分配版本后缀",
    )
    confidence: float = Field(default=0.25, ge=0.01, le=1)
    iou: float = Field(default=0.5, gt=0, le=1)
    applicability: Applicability | None = None
    training_gsd_cm: float | None = Field(
        default=None, gt=0, allow_inf_nan=False,
        description="模型输入的固定训练 GSD（厘米/像元），已知时填写；可从一致的训练样本元数据推导")


class DefaultModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot: str = Field(pattern=r"^(legacy:[a-z_]+|task:[a-z_]+)$",
                      description="legacy:<algorithm> or task:<model task>")
    model_id: str | None = Field(default=None, max_length=64, description="None restores the built-in default")
    reason: str = Field(default="", max_length=300)
    task_id: str | None = Field(default=None, max_length=128)


class DeleteModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(default="", max_length=300)
