from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Json = dict[str, Any]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Problem(BaseModel):
    title: str
    code: str
    status: int
    detail: str | None = None


class WorkspaceCreate(StrictModel):
    path: str
    name: str = Field(min_length=1, max_length=120)
    code: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    region_code: str = Field(pattern=r"^\d{6}$")
    default_params: Json = Field(default_factory=dict)


class PathRequest(StrictModel):
    path: str
    mode: Literal["selected", "source"] = "selected"


class ProjectUpdate(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    default_params: Json = Field(default_factory=dict)
    owner: str = ""
    description: str = ""


class ExperimentInput(StrictModel):
    code: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=120)
    crop: str = "水稻"
    variety_desc: str = ""
    soil: Json = Field(default_factory=dict)
    climate: Json = Field(default_factory=dict)
    fertilization: Json = Field(default_factory=dict)
    irrigation: Json = Field(default_factory=dict)
    field_count: int = Field(default=1, ge=1, le=99)
    plant_density: float | None = Field(default=None, gt=0)
    plot_size: Json = Field(default_factory=dict)
    params_override: Json = Field(default_factory=dict)


class Band(StrictModel):
    index: int = Field(ge=1, le=256)
    name: str = Field(min_length=1)
    role: str
    center_nm: float | None = Field(default=None, gt=0)


class SensorInput(StrictModel):
    name: str = Field(min_length=1)
    kind: Literal["rgb", "multispectral", "lidar"]
    bands: list[Band]

    @field_validator("bands")
    @classmethod
    def unique_bands(cls, bands: list[Band]) -> list[Band]:
        if len({b.index for b in bands}) != len(bands):
            raise ValueError("波段序号重复")
        return bands


class ObservationInput(StrictModel):
    experiment_id: str
    code: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=120)
    observed_at: str
    growth_stage: str | None = Field(default=None, max_length=80)
    location: str = ""
    sensor_profile_id: str
    flight: Json = Field(default_factory=dict)
    remark: str = ""
    params_override: Json = Field(default_factory=dict)

    @field_validator("observed_at")
    @classmethod
    def valid_date(cls, value: str) -> str:
        from datetime import datetime

        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value


class LayerStyle(BaseModel):
    model_config = ConfigDict(extra="allow")
    bands: list[int] = Field(default_factory=lambda: [1])
    stretch: str = "percentile"
    colormap: str = ""
    semantic_background_visible: bool = False
    opacity: float = 1
    visible: bool = True
    order: int = 0


class CalibrationBand(BaseModel):
    index: int
    name: str
    colorinterp: str
    scale: float | None
    offset: float | None
    unit: str | None


class CalibrationHeader(BaseModel):
    revision: str
    bands: list[CalibrationBand]
    physical_quantity: str | None
    supported_inputs: list[Literal["digital_number", "toa_reflectance", "radiance"]]


class DatasetMeta(BaseModel):
    model_config = ConfigDict(extra="allow")
    count: int = 0
    width: int = 0
    height: int = 0
    resolution: list[float] = Field(default_factory=list)
    statistics: list[Json] = Field(default_factory=list)
    row_count: int = 0


class RecordData(BaseModel):
    model_config = ConfigDict(extra="allow")
    kind: str = ""
    crs: str = ""
    bbox: list[float] = Field(default_factory=list)
    style: LayerStyle = Field(default_factory=LayerStyle)
    meta: DatasetMeta = Field(default_factory=DatasetMeta)
    size_bytes: int = 0
    thumbnail_rel: str = ""
    observed_at: str = ""


class Record(BaseModel):
    id: str
    code: str = ""
    name: str = ""
    parent_id: str | None = None
    data: RecordData
    created_at: str
    updated_at: str


class WorkspaceView(BaseModel):
    path: str | None
    project: Record | None


class Health(BaseModel):
    version: str
    status: str
    workspace: str | None
    gpu: Json
    repair_id: str | None = None


class FieldInput(StrictModel):
    observation_id: str
    code: str | None = Field(default=None, pattern=r"^F\d{2}$")
    name: str = Field(min_length=1)
    crs: str


class Geometry(BaseModel):
    type: Literal["Polygon", "MultiPolygon"]
    coordinates: list[Any]


class PlotFeature(StrictModel):
    type: Literal["Feature"] = "Feature"
    id: str | None = None
    geometry: Geometry
    properties: Json = Field(default_factory=dict)


class PlotCollection(StrictModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[PlotFeature]
    crs: str
    revision: int = 0


class PlotSave(PlotCollection):
    observation_id: str
    field_id: str
    ignore_overlaps: bool = False
    recode: dict[str, int] = Field(default_factory=dict)


class PlotResult(PlotCollection):
    warnings: list[str] = Field(default_factory=list)


class TemplateInput(StrictModel):
    name: str = Field(min_length=1)
    rows: int = Field(ge=1, le=100)
    columns: int = Field(ge=1, le=100)
    width: float = Field(gt=0, le=10000)
    height: float = Field(gt=0, le=10000)
    gap_x: float = Field(default=0.5, ge=0)
    gap_y: float = Field(default=0.5, ge=0)
    angle: float = Field(default=0, ge=-360, le=360)
    origin_x: float
    origin_y: float
    crs: str


class ApplyPlots(StrictModel):
    source_observation_id: str
    target_observation_id: str


class ImportInput(StrictModel):
    path: str
    observation_id: str
    kind: Literal["raster", "table", "pointcloud"] = "raster"


class VectorImport(StrictModel):
    path: str
    observation_id: str


class VectorExport(StrictModel):
    path: str
    observation_id: str
    format: Literal["GeoJSON", "GPKG", "ESRI Shapefile"]


class DatasetUpdate(StrictModel):
    name: str = Field(min_length=1)
    style: Json = Field(default_factory=dict)


class ElevationMetadata(StrictModel):
    data_role: Literal["dsm", "dtm"]
    vertical_unit: Literal["m", "cm", "mm", "ft"]
    vertical_datum: str = Field(default="", max_length=120)
    expected_revision: str


class AutoLabelInput(StrictModel):
    dataset_id: str
    # Either an add-in from the model library, or a user-picked file with its provenance.
    model_id: str | None = None
    model_path: str | None = None
    model_sha256: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")
    model_source: str | None = Field(default=None, min_length=1)
    mode: Literal["overview", "tiled"] = "overview"
    confidence: float = Field(default=0.35, ge=0.01, le=1)
    iou: float = Field(default=0.45, gt=0, le=1)
    tile_size: int = Field(default=4096, ge=256, le=32768)
    device: Literal["cpu", "cuda:0"] = "cuda:0"

    @model_validator(mode="after")
    def model_reference(self) -> AutoLabelInput:
        file = [self.model_path, self.model_sha256, self.model_source]
        if self.model_id is None and not all(file):
            raise ValueError("model_id or model_path/sha256/source required")
        return self


class JobResult(BaseModel):
    op: str | None = None
    study_id: str | None = None
    study: Json | None = None
    datasets: list[Json] = Field(default_factory=list)
    dataset_ids: list[str] = Field(default_factory=list)
    items: list[Json] = Field(default_factory=list)
    dataset: Json | None = None
    dataset_id: str | None = None
    pending: PlotCollection | None = None
    output_path: str | None = None
    device: str | None = None
    model: Json | None = None
    artifact_ids: list[str] = Field(default_factory=list)
    execution: Json | None = None
    files: list[str] = Field(default_factory=list)
    measurement_ids: list[str] = Field(default_factory=list)
    algorithm_run_id: str | None = None
    analysis_id: str | None = None
    report_id: str | None = None
    pointcloud_result_id: str | None = None
    regression_id: str | None = None
    summary: Json | None = None


class JobRuntime(BaseModel):
    gdal_cache_mb: int
    mode: Literal["auto", "manual"]
    available_mb: int
    env_override: bool = False


class JobView(BaseModel):
    id: str
    type: str
    title: str
    state: str
    progress: float
    message: str
    params: Json
    result: JobResult | None = None
    error_code: str | None = None
    error_detail: str | None = None
    created_at: str
    finished_at: str | None = None
    runtime: JobRuntime | None = None
    operation_key: str | None = None
    owner_run_id: str | None = None
    workspace_id: str | None = None
    workspace_epoch: str | None = None
    execution_policy: Json | None = None
    deadline_at: str | None = None
    started_at: str | None = None
    process_identity: Json | None = None
    publication_state: str | None = None
    supervisor_state: str | None = None
    cancel_requested_at: str | None = None


class JobSettings(StrictModel):
    gdal_cache_mode: Literal["auto", "manual"] = "auto"
    gdal_cache_mb: int | None = Field(default=None, strict=True)


TtsVoice = Literal["stella", "tide"]


class SettingsUpdate(StrictModel):
    theme: Literal["light", "dark"] | None = None
    layout: Json | None = None
    preferences: Json | None = None
    jobs: JobSettings | None = None
    agent_web_search: bool | None = None
    deepseek_tts_voice: TtsVoice | None = None


class DraftInput(StrictModel):
    collection: PlotCollection


class EffectiveParams(BaseModel):
    values: Json
    sources: dict[str, str]


class SettingsView(BaseModel):
    theme: Literal["light", "dark"] = "light"
    recent: list[str] = Field(default_factory=list)
    layout: Json | None = None
    preferences: Json = Field(default_factory=dict)
    jobs: JobSettings = Field(default_factory=JobSettings)
    agent_web_search: bool = True
    deepseek_tts_voice: TtsVoice = "stella"


class SystemResources(BaseModel):
    total_mb: int
    available_mb: int
    cpu_slots: int
    auto_cache_mb: int
    effective_cache_mb: int
    mode: Literal["auto", "manual"]
    env_override: bool


class CpuTelemetry(BaseModel):
    model: str
    percent: float
    per_core: list[float] = Field(default_factory=list)
    physical_cores: int
    logical_cores: int
    freq_mhz: float | None = None
    freq_max_mhz: float | None = None
    app_percent: float = 0.0


class MemoryTelemetry(BaseModel):
    percent: float
    used_bytes: int
    available_bytes: int
    total_bytes: int
    swap_percent: float = 0.0
    swap_used_bytes: int = 0
    swap_total_bytes: int = 0
    app_rss_bytes: int = 0


class GpuDeviceTelemetry(BaseModel):
    index: int
    name: str
    driver: str | None = None
    utilization_percent: float
    memory_utilization_percent: float | None = None
    memory_used_bytes: int
    memory_total_bytes: int
    memory_percent: float
    temperature_c: float | None = None
    power_w: float | None = None
    power_limit_w: float | None = None
    clock_mhz: int | None = None
    memory_clock_mhz: int | None = None
    fan_percent: float | None = None


class DiskTelemetry(BaseModel):
    read_bytes_per_sec: float = 0.0
    write_bytes_per_sec: float = 0.0
    used_bytes: int = 0
    total_bytes: int = 0
    percent: float = 0.0
    mount: str = ""


class SystemTelemetry(BaseModel):
    timestamp: float
    uptime_seconds: float
    cpu: CpuTelemetry
    memory: MemoryTelemetry
    gpus: list[GpuDeviceTelemetry] = Field(default_factory=list)
    gpu_provider: Literal["nvml", "nvidia-smi", "none"] = "none"
    cuda_available: bool = False
    disk: DiskTelemetry


class ObservationStats(BaseModel):
    observation_id: str
    plots: int
    plot_crops: int = 0
    rasters: int
    tables: int
    pointclouds: int
    thumbnail_dataset_id: str | None = None


class DeleteSummary(BaseModel):
    deleted: bool
    observations: int = 0
    datasets: int = 0
    plots: int = 0


class ViewState(StrictModel):
    observation_id: str = ""
    dataset_id: str = ""
    vector_style: Json = Field(default_factory=dict)
    map_view: Json = Field(default_factory=dict)


class WorkspaceBootstrap(WorkspaceView):
    """The project tree and last observation's metadata for the first workspace view."""

    cursor: int
    experiments: list[Record]
    observations: list[Record]
    sensors: list[Record]
    view_state: ViewState
    fields: list[Record]
    datasets: list[Record]
    preview_dataset_id: str | None


class JobSnapshot(BaseModel):
    path: str
    workspace_epoch: str
    cursor: int
    jobs: list[JobView]


class CrsView(BaseModel):
    code: str
    definition: str
    name: str


class CrsDefinitionInput(StrictModel):
    crs: str = Field(min_length=1, max_length=65536)


class CrsOption(BaseModel):
    code: str
    name: str
    kind: str
    recommended: bool


class CrsResolution(BaseModel):
    resolution: float
    unit: str
    geographic: bool


class ToolDraft(StrictModel):
    state: Json


class TableRows(BaseModel):
    rows: list[Json]
    total: int


class IdentifyResult(BaseModel):
    values: list[float | None]
    coordinates: list[float]


class District(BaseModel):
    code: str
    name: str


class About(BaseModel):
    version: str


class LogLines(BaseModel):
    lines: list[str]
    file: str | None = None
    directory: str | None = None


class PlotFieldInput(StrictModel):
    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
    label: str = Field(min_length=1, max_length=40)
    type: Literal["text", "number", "enum", "date"] = "text"
    required: bool = False
    enumeration: list[str] = Field(default_factory=list)
