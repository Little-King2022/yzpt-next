from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

from ..schemas import JobView
from .artifacts import ArtifactView
from .proposals import HandoffView, ProposalView
from .references import EntityReference

ProviderProtocol = Literal["openai", "openai-compatible", "google-vertex"]
ProfileId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
ModelId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
MAX_MODEL_PROFILES = 50
# Runs used to stop at request, tool, token and time budgets. Stored settings and run snapshots may
# still carry these keys; they are accepted and ignored.
RETIRED_BUDGET_KEYS = frozenset({"max_requests", "max_tool_calls", "max_tokens", "max_runtime_seconds"})


class AgentModelOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_timeout: float = Field(default=60, ge=1, le=300)
    context_window: int = Field(default=256000, ge=8192, le=2000000)
    compaction_threshold: float = Field(default=0.7, ge=0.2, le=0.85)
    supports_vision: bool = False
    reasoning_effort: Literal["default", "off", "low", "medium", "high"] = "default"
    reasoning_effort_supported: bool = False
    show_reasoning: bool = False

    @model_validator(mode="before")
    @classmethod
    def drop_retired_budget(cls, value: Any) -> Any:
        if isinstance(value, dict) and RETIRED_BUDGET_KEYS & value.keys():
            return {key: item for key, item in value.items() if key not in RETIRED_BUDGET_KEYS}
        return value


def model_base_url(value: str | None) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    parsed = urlsplit(value)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or "\\" in value
            or any(char.isspace() or not char.isprintable() for char in value)):
        raise ValueError("invalid model endpoint")
    if parsed.port == 0:
        raise ValueError("invalid model port")
    if parsed.username is not None or parsed.password is not None or "?" in value or "#" in value:
        raise ValueError("endpoint must not contain credentials or query parameters")
    return value.rstrip("/")


class AgentModelConfig(AgentModelOptions):
    profile_id: ProfileId | None = None
    provider: ProviderProtocol = "openai-compatible"
    model_id: str = Field(default="", max_length=200)
    base_url: str | None = None
    credential_ref: ProfileId | None = None

    _validate_address = field_validator("base_url")(model_base_url)


class AgentProfileModel(AgentModelOptions):
    model_id: ModelId
    enabled: bool = True


class AgentProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: ProfileId
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    provider: ProviderProtocol = "openai-compatible"
    base_url: str | None = Field(default=None, max_length=2048)
    enabled: bool | None = None
    models: list[AgentProfileModel] = Field(default_factory=list, max_length=1000)
    selected_model_id: ModelId | None = None

    _validate_address = field_validator("base_url")(model_base_url)


class StoredAgentProfile(AgentProfile):
    credential_ref: ProfileId | None = None


class AgentProfileView(AgentProfile):
    credential_available: bool


class AgentProfilesWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profiles: list[AgentProfile] = Field(max_length=MAX_MODEL_PROFILES)
    active_profile_id: ProfileId | None = None
    api_keys: dict[ProfileId, Annotated[SecretStr, Field(min_length=1, max_length=4096)] | None] = (
        Field(default_factory=dict, max_length=MAX_MODEL_PROFILES)
    )


class AgentConfigView(BaseModel):
    configured: bool
    config: AgentModelConfig
    credential_available: bool
    protocol: Literal[7] = 7
    reason: str | None = None


class AgentModelSelection(BaseModel):
    profile_id: ProfileId
    model_id: ModelId


class AgentModelChoice(AgentModelSelection):
    profile_name: str
    model: AgentProfileModel


class AgentProfilesView(BaseModel):
    profiles: list[AgentProfileView]
    active_profile_id: ProfileId | None
    active: AgentConfigView
    model_defaults: AgentModelOptions
    available_models: list[AgentModelChoice]
    deepseek_tts_available: bool = False


WebMode = Literal["off", "search", "deep_search"]


class AgentRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=32000)
    conversation_id: str | None = Field(default=None, max_length=128)
    observation_id: str | None = Field(default=None, max_length=128)
    experiment_id: str | None = Field(default=None, max_length=128)
    references: list[EntityReference] = Field(default_factory=list, max_length=30)
    attachment_ids: list[str] = Field(default_factory=list, max_length=20)
    reasoning_effort: Literal["default", "off", "low", "medium", "high"] | None = None
    web_mode: WebMode = "off"
    replaces_run_id: str | None = Field(default=None, max_length=100)
    model_selection: AgentModelSelection | None = None
    task_id: str | None = Field(default=None, max_length=128)


class AgentControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=128)


class AgentInput(AgentControl):
    prompt: str = Field(min_length=1, max_length=32000)
    new_intent: bool = False


class AgentContinue(AgentControl):
    answer: bool = False


class AgentApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_call_id: str = Field(min_length=1, max_length=200)
    approved: bool


class AgentApproval(AgentControl):
    decisions: list[AgentApprovalDecision] = Field(min_length=1, max_length=32)


class AgentPendingApproval(BaseModel):
    tool_call_id: str
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentSessionView(BaseModel):
    id: str
    title: str
    current_run_id: str | None = None
    created_at: str
    updated_at: str
    title_source: Literal["prompt", "auto", "manual"] | None = None
    folder_id: str | None = None
    pinned: bool = False
    model_selection: AgentModelSelection | None = None


class AgentTitleResult(BaseModel):
    scheduled: bool
    session: AgentSessionView | None = None


class AgentSessionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)


class WatchedJob(BaseModel):
    id: str
    title: str


class AgentRunView(BaseModel):
    id: str
    conversation_id: str
    parent_run_id: str | None = None
    root_run_id: str | None = None
    prompt: str
    status: Literal[
        "queued", "running", "waiting_job", "waiting_input", "waiting_approval", "paused", "completed",
        "failed", "cancelled", "interrupted", "budget_exhausted",
    ]
    observation_id: str | None = None
    experiment_id: str | None = None
    workspace_id: str
    workspace_epoch: str
    created_at: str
    finished_at: str | None = None
    error_code: str | None = None
    message: str | None = None
    continuation_run_id: str | None = None
    answer_continuation: bool = False
    replaces_run_id: str | None = None
    web_mode: WebMode = "off"
    imported: bool = False
    archived_at: str | None = None
    archive_index: int = 0
    archived_attachments: list[str] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] = Field(default_factory=dict)
    plan: dict[str, Any] = Field(default_factory=dict)
    context_usage: dict[str, Any] = Field(default_factory=dict)
    references: list[dict[str, Any]] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    reasoning_effort: str | None = None
    model_selection: AgentModelSelection | None = None
    ui_surfaces: dict[str, Any] = Field(default_factory=dict)
    pending_approvals: list[AgentPendingApproval] = Field(default_factory=list)
    watched_jobs: list[WatchedJob] = Field(default_factory=list)


class AgentEventView(BaseModel):
    schema_version: int = 1
    event_id: int
    at: str
    workspace_id: str
    run_id: str
    type: str
    payload: dict[str, Any]


class AgentControlView(BaseModel):
    request_id: str
    run_id: str
    action: str
    status: str
    outcome: str | None = None
    successor_run_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    received_at: str | None = None
    acknowledged_at: str | None = None


class AgentSnapshot(BaseModel):
    workspace_id: str
    workspace_epoch: str
    cursor: int
    runs: list[AgentRunView]
    jobs: list[JobView]
    controls: list[AgentControlView] = Field(default_factory=list)
    artifacts: list[ArtifactView] = Field(default_factory=list)
    sessions: list[AgentSessionView] = Field(default_factory=list)
    proposals: list[ProposalView] = Field(default_factory=list)
    handoffs: list[HandoffView] = Field(default_factory=list)
    folders: list[dict[str, Any]] = Field(default_factory=list)
