from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..schemas import JobView
from .artifacts import ArtifactView
from .proposals import HandoffView, ProposalView
from .references import EntityReference


class AgentModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["openai", "openai-compatible"] = "openai-compatible"
    model_id: str = Field(default="", max_length=200)
    base_url: str | None = None
    credential_ref: str = "YZPT_AGENT_API_KEY"
    request_timeout: float = Field(default=60, ge=1, le=300)
    max_requests: int = Field(default=128, ge=1, le=1000)
    max_tool_calls: int = Field(default=512, ge=1, le=4096)
    max_tokens: int = Field(default=4000000, ge=1000, le=100000000)
    max_runtime_seconds: float = Field(default=1800, ge=5, le=86400)
    context_window: int = Field(default=256000, ge=8192, le=2000000)
    compaction_threshold: float = Field(default=0.7, ge=0.2, le=0.85)
    supports_vision: bool = False
    reasoning_effort: Literal["default", "off", "low", "medium", "high"] = "default"
    reasoning_effort_supported: bool = False
    show_reasoning: bool = False

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str | None) -> str | None:
        if not value:
            return None
        from urllib.parse import urlsplit

        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("invalid model endpoint")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("endpoint must not contain credentials or query parameters")
        return value.rstrip("/")

    @field_validator("credential_ref")
    @classmethod
    def validate_credential_ref(cls, value: str) -> str:
        import re

        if not (re.fullmatch(r"YZPT_AGENT_[A-Z0-9_]*KEY", value)
                or re.fullmatch(r"env:[A-Za-z_][A-Za-z0-9_]{0,127}", value)
                or re.fullmatch(r"windows:[A-Za-z0-9_-]{1,80}", value)):
            raise ValueError("invalid credential reference")
        return value


class AgentConfigView(BaseModel):
    configured: bool
    config: AgentModelConfig
    credential_available: bool
    protocol: Literal[7] = 7
    reason: str | None = None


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


class AgentControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=128)


class AgentInput(AgentControl):
    prompt: str = Field(min_length=1, max_length=32000)
    new_intent: bool = False


class AgentBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_requests: int = Field(default=128, ge=1, le=1000)
    max_tool_calls: int = Field(default=512, ge=1, le=4096)
    max_tokens: int = Field(default=4000000, ge=1000, le=100000000)
    max_runtime_seconds: float = Field(default=1800, ge=5, le=86400)


class AgentContinue(AgentControl):
    budget: AgentBudget | None = None


class AgentSessionView(BaseModel):
    id: str
    title: str
    current_run_id: str | None = None
    created_at: str
    updated_at: str
    title_source: Literal["prompt", "auto", "manual"] | None = None
    folder_id: str | None = None
    pinned: bool = False


class AgentSessionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)


class AgentRunView(BaseModel):
    id: str
    conversation_id: str
    parent_run_id: str | None = None
    root_run_id: str | None = None
    prompt: str
    status: Literal[
        "queued", "running", "waiting_job", "waiting_input", "paused", "completed", "failed",
        "cancelled", "interrupted", "budget_exhausted",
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
    usage: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] = Field(default_factory=dict)
    plan: dict[str, Any] = Field(default_factory=dict)
    context_usage: dict[str, Any] = Field(default_factory=dict)
    references: list[dict[str, Any]] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    reasoning_effort: str | None = None
    a2ui_surfaces: dict[str, Any] = Field(default_factory=dict)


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
