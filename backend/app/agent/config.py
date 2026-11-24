from __future__ import annotations

import re
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from ..core import Settings, UserError, uid
from .credentials import (
    copy_credential,
    delete_credential,
    read_credential,
    write_credential,
)
from .models import (
    MAX_MODEL_PROFILES,
    AgentConfigView,
    AgentModelChoice,
    AgentModelConfig,
    AgentModelOptions,
    AgentModelSelection,
    AgentProfile,
    AgentProfileModel,
    AgentProfilesView,
    AgentProfilesWrite,
    AgentProfileView,
    StoredAgentProfile,
)

OPENAI_BASE_URL = "https://api.openai.com/v1"
GOOGLE_VERTEX_ORIGIN = ("https", "aiplatform.googleapis.com", 443)
GOOGLE_VERTEX_PATH = re.compile(r"/v1(?:/projects/[a-z0-9-]+/locations/global)?")
GOOGLE_VERTEX_MODEL_ID = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*")
DEEPSEEK_ORIGIN = ("https", "api.deepseek.com", 443)
MINIMAX_ORIGINS = {("https", "api.minimax.cn", 443), ("https", "api.minimax.io", 443)}
SETTINGS_KEY = "agent_profiles"
PRESET_PROFILES = (
    StoredAgentProfile(id="preset-openai", name="OpenAI", provider="openai", base_url=OPENAI_BASE_URL),
    StoredAgentProfile(id="preset-deepseek", name="DeepSeek", base_url="https://api.deepseek.com"),
    StoredAgentProfile(id="preset-minimax", name="MiniMax", base_url="https://api.minimax.cn/v1"),
)


def endpoint(profile: AgentProfile | AgentModelConfig) -> str | None:
    return profile.base_url or (OPENAI_BASE_URL if profile.provider == "openai" else None)


def origin(url: str | None) -> tuple[str, str | None, int] | None:
    if not url:
        return None
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


PRESET_ORIGINS = frozenset(origin(item.base_url) for item in PRESET_PROFILES)


def with_presets(profiles: list[StoredAgentProfile]) -> list[StoredAgentProfile]:
    ids = {item.id for item in profiles}
    names = {item.name.casefold() for item in profiles}
    origins = {origin(endpoint(item)) for item in profiles}
    additional = [
        item.model_copy(deep=True) for item in PRESET_PROFILES
        if item.id not in ids and item.name.casefold() not in names and origin(item.base_url) not in origins
    ]
    return profiles + additional[:max(0, MAX_MODEL_PROFILES - len(profiles))]


def requires_key(profile: StoredAgentProfile | AgentModelConfig) -> bool:
    return (bool(profile.credential_ref) or profile.provider in {"openai", "google-vertex"}
            or origin(endpoint(profile)) in PRESET_ORIGINS)


def valid_vertex_endpoint(address: str | None) -> bool:
    return bool(address and origin(address) == GOOGLE_VERTEX_ORIGIN and GOOGLE_VERTEX_PATH.fullmatch(urlsplit(address).path))


class ModelConfiguration:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _profiles(self) -> tuple[list[StoredAgentProfile], str | None]:
        data = self.settings.read().get(SETTINGS_KEY, {})
        try:
            profiles = [StoredAgentProfile.model_validate(item) for item in data["profiles"]] if data else []
            if not data.get("presets_initialized"):
                profiles = with_presets(profiles)
            active_id = data.get("active_profile_id")
            for profile in profiles:
                if profile.enabled is None:
                    profile.enabled = profile.id == active_id
            return profiles, active_id
        except (AttributeError, KeyError, TypeError, ValidationError):
            raise UserError("模型配置无效", "invalid_model_config", 409) from None

    @staticmethod
    def _deepseek_tts_model(profile: StoredAgentProfile) -> bool:
        return (
            profile.enabled is True
            and origin(endpoint(profile)) == DEEPSEEK_ORIGIN
            and any(model.enabled for model in profile.models)
        )

    def deepseek_key(self) -> str | None:
        profiles, active_id = self._profiles()
        for profile in sorted(profiles, key=lambda item: item.id != active_id):
            if self._deepseek_tts_model(profile):
                if key := read_credential(self.settings, profile.credential_ref):
                    return key
        return None

    @staticmethod
    def _model_config(profile: StoredAgentProfile, model: AgentProfileModel | None) -> AgentModelConfig:
        return AgentModelConfig(
            **(model.model_dump(exclude={"enabled"}) if model else {}),
            profile_id=profile.id,
            provider=profile.provider, base_url=endpoint(profile), credential_ref=profile.credential_ref,
        )

    def read(self) -> AgentModelConfig:
        return self.view().config

    def view(self, selection: AgentModelSelection | None = None) -> AgentConfigView:
        profiles, active_id = self._profiles()
        if selection is None:
            statuses = {item.id: bool(read_credential(self.settings, item.credential_ref)) for item in profiles}
            return self._default(profiles, active_id, statuses)
        profile = next((item for item in profiles if item.id == selection.profile_id and item.enabled), None)
        model = next((item for item in profile.models if item.model_id == selection.model_id and item.enabled), None) if profile else None
        if profile is None or model is None:
            raise UserError("所选模型未启用或已删除", "model_selection_unavailable", 409)
        return self._view(self._model_config(profile, model))

    @staticmethod
    def _reason(config: AgentModelConfig, available: bool) -> str | None:
        reason = None
        if not config.model_id:
            reason = "model_not_configured"
        elif not endpoint(config):
            reason = "model_endpoint_missing"
        elif requires_key(config) and not available:
            reason = "model_credential_missing"
        return reason

    def _view(self, config: AgentModelConfig) -> AgentConfigView:
        available = bool(read_credential(self.settings, config.credential_ref))
        reason = self._reason(config, available)
        return AgentConfigView(configured=reason is None, config=config, credential_available=available, reason=reason)

    def _default(self, profiles: list[StoredAgentProfile], active_id: str | None, statuses: dict[str, bool]) -> AgentConfigView:
        fallback = self._view(AgentModelConfig())
        for profile in sorted(profiles, key=lambda item: item.id != active_id):
            if not profile.enabled:
                continue
            enabled = [item for item in profile.models if item.enabled]
            model = next((item for item in enabled if item.model_id == profile.selected_model_id), enabled[0] if enabled else None)
            config = self._model_config(profile, model)
            available = statuses[profile.id]
            reason = self._reason(config, available)
            view = AgentConfigView(configured=reason is None, config=config, credential_available=available, reason=reason)
            if view.configured:
                return view
            if fallback.config.profile_id is None:
                fallback = view
        return fallback

    def profiles_view(self) -> AgentProfilesView:
        profiles, active_id = self._profiles()
        statuses = {item.id: bool(read_credential(self.settings, item.credential_ref)) for item in profiles}
        return AgentProfilesView(
            profiles=[AgentProfileView(
                **item.model_dump(exclude={"credential_ref"}),
                credential_available=statuses[item.id],
            ) for item in profiles],
            active_profile_id=active_id,
            active=self._default(profiles, active_id, statuses),
            model_defaults=AgentModelOptions(),
            deepseek_tts_available=any(self._deepseek_tts_model(profile) and statuses[profile.id]
                                      for profile in profiles),
            available_models=[
                AgentModelChoice(profile_id=profile.id, profile_name=profile.name, model_id=model.model_id, model=model)
                for profile in profiles if profile.enabled and endpoint(profile)
                and (statuses[profile.id] or not requires_key(profile))
                for model in profile.models if model.enabled
            ],
        )

    def save_profiles(self, body: AgentProfilesWrite) -> AgentProfilesView:
        ids = {item.id for item in body.profiles}
        if len(ids) != len(body.profiles) or (body.active_profile_id and body.active_profile_id not in ids):
            raise UserError("供应商档案无效", "invalid_model_profiles")
        if not body.api_keys.keys() <= ids:
            raise UserError("密钥未关联到供应商", "invalid_model_credential")
        for profile in body.profiles:
            models = {model.model_id for model in profile.models}
            if len(models) != len(profile.models) or (profile.selected_model_id and profile.selected_model_id not in models):
                raise UserError("模型重复或所选模型不存在", "invalid_profile_models")
            if profile.provider == "google-vertex":
                if profile.base_url and not valid_vertex_endpoint(profile.base_url):
                    raise UserError("Google Vertex AI 全局 API 地址无效", "invalid_model_endpoint")
                if any(not GOOGLE_VERTEX_MODEL_ID.fullmatch(model) for model in models):
                    raise UserError("Gemini 模型 ID 格式无效", "invalid_profile_models")
        with self.settings.lock:
            previous = {item.id: item for item in self._profiles()[0]}
            stored: list[StoredAgentProfile] = []
            created: list[str] = []
            try:
                for profile in body.profiles:
                    existing = previous.get(profile.id)
                    reference = existing.credential_ref if existing and origin(endpoint(existing)) == origin(endpoint(profile)) else None
                    if profile.id in body.api_keys:
                        secret = body.api_keys[profile.id]
                        reference = None
                        if secret is not None:
                            value = secret.get_secret_value()
                            if not endpoint(profile) or not value.isascii() or any(char.isspace() or not char.isprintable() for char in value):
                                raise UserError("API 地址或密钥格式无效", "invalid_model_credential")
                            reference = uid()
                            created.append(reference)
                            write_credential(self.settings, reference, value)
                    enabled = profile.enabled if profile.enabled is not None else profile.id == body.active_profile_id
                    stored.append(StoredAgentProfile(
                        **profile.model_dump(exclude={"enabled"}), enabled=enabled, credential_ref=reference,
                    ))
                self.settings.write({SETTINGS_KEY: {
                    "profiles": [item.model_dump(mode="json") for item in stored],
                    "active_profile_id": body.active_profile_id,
                    "presets_initialized": True,
                }})
            except Exception:
                for reference in created:
                    delete_credential(self.settings, reference)
                raise
            retained = {item.credential_ref for item in stored}
            for item in previous.values():
                if item.credential_ref and item.credential_ref not in retained:
                    delete_credential(self.settings, item.credential_ref)
            return self.profiles_view()

    async def discover_models(self, profile_id: str, *, check_only: bool = False) -> list[str]:
        profile = next((item for item in self._profiles()[0] if item.id == profile_id), None)
        if not profile:
            raise UserError("供应商不存在", "model_profile_missing", 404)
        address = endpoint(profile)
        if not address:
            raise UserError("尚未配置 API 地址", "model_endpoint_missing")
        key = read_credential(self.settings, profile.credential_ref)
        if requires_key(profile) and not key:
            raise UserError("API 密钥不可用", "model_credential_missing", 409)
        if profile.provider == "google-vertex":
            if not check_only:
                raise UserError("请手动添加 Gemini 模型 ID", "model_discovery_failed", 502)
            enabled = [item.model_id for item in profile.models if item.enabled]
            model = profile.selected_model_id if profile.selected_model_id in enabled else next(iter(enabled), None)
            if not model:
                raise UserError("请先添加 Gemini 模型", "model_not_configured", 409)
            if not valid_vertex_endpoint(address) or not GOOGLE_VERTEX_MODEL_ID.fullmatch(model):
                raise UserError("Gemini API 地址或模型 ID 无效", "invalid_model_config", 409)
            try:
                async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                    response = await client.post(
                        f"{address}/publishers/google/models/{model}:countTokens",
                        headers={"x-goog-api-key": key},
                        json={"contents": [{"role": "user", "parts": [{"text": "ping"}]}]},
                    )
                    if response.status_code in (401, 403):
                        raise UserError("供应商拒绝访问，请检查 API 密钥", "model_credential_rejected", 502)
                    response.raise_for_status()
                return []
            except httpx.HTTPError:
                raise UserError("Gemini 连接检查失败，请检查 API 地址和模型 ID", "model_discovery_failed", 502) from None
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                response = await client.get(f"{address}/models", headers=headers)
                if response.status_code in (401, 403):
                    raise UserError("供应商拒绝访问，请检查 API 密钥", "model_credential_rejected", 502)
                response.raise_for_status()
                entries = response.json()["data"]
                if not isinstance(entries, list):
                    raise ValueError
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise UserError("获取模型列表失败，请检查 API 地址或手动添加模型", "model_discovery_failed", 502) from None
        ids = {
            entry["id"].strip() for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("id"), str)
            and 1 <= len(entry["id"].strip()) <= 200 and (not key or key not in entry["id"])
        }
        return sorted(ids)[:1000]

    def install_snapshot(self, config: AgentModelConfig, source: Settings | None = None) -> None:
        if not config.model_id:
            raise UserError("尚未配置可用模型", "model_not_configured", 409)
        if source is not None and config.credential_ref:
            copy_credential(source, self.settings, config.credential_ref)
        profile = StoredAgentProfile(
            id=config.profile_id or "snapshot", name="Configured provider", provider=config.provider, base_url=config.base_url, enabled=True,
            credential_ref=config.credential_ref, selected_model_id=config.model_id,
            models=[{"model_id": config.model_id, **config.model_dump(include=set(AgentModelOptions.model_fields))}],
        )
        self.settings.write({SETTINGS_KEY: {
            "profiles": [profile.model_dump(mode="json")], "active_profile_id": profile.id, "presets_initialized": True,
        }})

    def model(self, config: AgentModelConfig | None = None):
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        config = config or self.read()
        key = read_credential(self.settings, config.credential_ref)
        if reason := self._reason(config, bool(key)):
            raise UserError("尚未配置可用模型", reason, 409)
        base_url = endpoint(config)
        if config.provider == "google-vertex":
            from google.genai import Client
            from google.genai.types import HttpOptions, ResourceScope
            from pydantic_ai.models.google import GoogleModel
            from pydantic_ai.providers.google_cloud import GoogleCloudProvider

            if not valid_vertex_endpoint(base_url) or not GOOGLE_VERTEX_MODEL_ID.fullmatch(config.model_id):
                raise UserError("Gemini API 地址或模型 ID 无效", "invalid_model_config", 409)
            # The configured URL already includes the API version and optional project location.
            client = Client(vertexai=True, api_key=key, http_options=HttpOptions(
                base_url=base_url, base_url_resource_scope=ResourceScope.COLLECTION,
                timeout=int(config.request_timeout * 1000),
                client_args={"follow_redirects": False}, async_client_args={"follow_redirects": False},
            ))
            return GoogleModel(config.model_id, provider=GoogleCloudProvider(client=client))
        provider = OpenAIProvider(api_key=key or "local-model-no-key", base_url=base_url)
        if origin(base_url) == DEEPSEEK_ORIGIN:
            from pydantic_ai.providers.deepseek import DeepSeekProvider

            # The DeepSeek profile handles reasoning_content replay, forced tool choice and max_tokens.
            return OpenAIChatModel(config.model_id, provider=DeepSeekProvider(openai_client=provider.client))
        if config.model_id.casefold() == "minimax-m3" and origin(base_url) in MINIMAX_ORIGINS:
            # Request a separate reasoning field for protocol replay even when display is off.
            return OpenAIChatModel(config.model_id, provider=provider,
                                   settings={"extra_body": {"reasoning_split": True}})
        return OpenAIChatModel(config.model_id, provider=provider)
