from __future__ import annotations

import os

from pydantic import ValidationError

from ..core import Settings, UserError
from .credentials import read_credential
from .models import AgentConfigView, AgentModelConfig


class ModelConfiguration:
    def __init__(self, settings: Settings):
        self.settings = settings

    def read(self) -> AgentModelConfig:
        values = self.settings.read().get("agent_model", {})
        overrides = {
            "provider": os.getenv("YZPT_AGENT_PROVIDER"),
            "model_id": os.getenv("YZPT_AGENT_MODEL"),
            "base_url": os.getenv("YZPT_AGENT_BASE_URL"),
            "credential_ref": os.getenv("YZPT_AGENT_CREDENTIAL_REF"),
        }
        try:
            return AgentModelConfig.model_validate(
                values | {key: value for key, value in overrides.items() if value is not None}
            )
        except (ValidationError, TypeError) as error:
            raise UserError("模型配置无效", "invalid_model_config", 409) from error

    def view(self) -> AgentConfigView:
        config = self.read()
        available = bool(read_credential(self.settings, config.credential_ref))
        reason = None
        if not config.model_id.strip():
            reason = "model_not_configured"
        elif config.provider == "openai-compatible" and not config.base_url:
            reason = "model_endpoint_missing"
        elif config.provider == "openai" and not available:
            reason = "model_credential_missing"
        return AgentConfigView(
            configured=reason is None, config=config,
            credential_available=available, reason=reason,
        )

    def write(self, config: AgentModelConfig) -> AgentConfigView:
        self.settings.write({"agent_model": config.model_dump(mode="json")})
        return self.view()

    def model(self, config: AgentModelConfig | None = None):
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        config = config or self.read()
        if not config.model_id.strip():
            raise UserError("尚未配置可用模型", "model_not_configured", 409)
        if config.provider == "openai-compatible" and not config.base_url:
            raise UserError("尚未配置模型服务地址", "model_endpoint_missing", 409)
        if config.provider == "openai" and not read_credential(self.settings, config.credential_ref):
            raise UserError("模型凭据不可用", "model_credential_missing", 409)
        # Explicit arguments prevent the provider from borrowing unrelated account environment.
        key = read_credential(self.settings, config.credential_ref) or "local-model-no-key"
        provider = OpenAIProvider(
            api_key=key,
            base_url=config.base_url or "https://api.openai.com/v1",
        )
        return OpenAIChatModel(config.model_id, provider=provider)
