"""Pluggable messaging channel interface and gateway coordinator for the Personal Bot."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal

from loguru import logger
from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ...core import UserError


class InboundChannelItem(BaseModel):
    channel: str
    sender_id: str
    message_id: str | None = None
    context_token: str | None = None
    kind: Literal["text", "image", "voice", "file", "video", "unknown"] = "text"
    text: str = ""
    media_path: str | None = None
    file_name: str | None = None
    media_error: str | None = None
    quoted_text: str | None = None
    quoted_kind: str | None = None
    quoted_media_path: str | None = None
    received_at: float


class InboundChannelBatch(BaseModel):
    channel: str
    sender_id: str
    context_token: str | None = None
    first_message_id: str
    items: list[InboundChannelItem] = Field(default_factory=list)


class ChannelHealthView(BaseModel):
    channel_id: str
    display_name: str
    enabled: bool
    connected: bool
    authenticated: bool
    owner_bound: bool
    verdict: Literal["ok", "warn", "bad", "disabled"]
    summary: str
    warnings: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)


InboundHandler = Callable[[InboundChannelBatch], Awaitable[None]]


class ChannelAdapter(ABC):
    channel_id: str
    display_name: str

    @abstractmethod
    def set_inbound_handler(self, handler: InboundHandler) -> None:
        ...

    @abstractmethod
    def start(self) -> None:
        ...

    @abstractmethod
    async def shutdown(self) -> None:
        ...

    @abstractmethod
    def health(self, *, offline: bool = True) -> ChannelHealthView:
        ...

    @abstractmethod
    async def send_proactive_text(self, text: str, *, idempotency_key: str | None = None) -> bool:
        ...

    @abstractmethod
    async def send_proactive_file(self, path: Path, *, idempotency_key: str | None = None) -> bool:
        ...


class ChannelGateway:
    """Registry of external messaging channels attached to the Personal Bot."""

    def __init__(self) -> None:
        self.adapters: dict[str, ChannelAdapter] = {}

    def register(self, adapter: ChannelAdapter) -> None:
        self.adapters[adapter.channel_id] = adapter

    def get(self, channel_id: str) -> ChannelAdapter:
        if channel_id not in self.adapters:
            raise UserError("消息渠道不存在", "channel_not_found", 404)
        return self.adapters[channel_id]

    def set_inbound_handler(self, handler: InboundHandler) -> None:
        for adapter in self.adapters.values():
            adapter.set_inbound_handler(handler)

    def start_all(self) -> None:
        for adapter in self.adapters.values():
            adapter.start()

    async def shutdown_all(self) -> None:
        for adapter in self.adapters.values():
            try:
                await adapter.shutdown()
            except Exception as error:
                logger.warning("Channel {} shutdown error ({})", adapter.channel_id, type(error).__name__)

    def list_health(self, *, offline: bool = True) -> list[ChannelHealthView]:
        return [adapter.health(offline=offline) for adapter in self.adapters.values()]

    async def broadcast_proactive(
        self,
        text: str,
        *,
        pre_files: list[Path] | None = None,
        files: list[Path] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, bool]:
        outcomes: dict[str, bool] = {}
        for channel_id, adapter in self.adapters.items():
            info = adapter.health(offline=True)
            if not (info.enabled and info.authenticated and info.owner_bound):
                continue
            try:
                sent_any = False
                if pre_files:
                    for idx, file_path in enumerate(pre_files[:5]):
                        if file_path.is_file():
                            try:
                                sent_pre = await adapter.send_proactive_file(
                                    file_path,
                                    idempotency_key=f"{idempotency_key}:pre:{idx}" if idempotency_key else None,
                                )
                                sent_any = sent_any or sent_pre
                            except Exception as error:
                                logger.warning("Proactive pre-file push on {} failed ({}): {}", channel_id, type(error).__name__, error)
                ok = True
                if text.strip():
                    ok = await adapter.send_proactive_text(
                        text,
                        idempotency_key=f"{idempotency_key}:text" if idempotency_key else None,
                    )
                if (ok or sent_any) and files:
                    for idx, file_path in enumerate(files[:5]):
                        if file_path.is_file():
                            try:
                                sent_f = await adapter.send_proactive_file(
                                    file_path,
                                    idempotency_key=f"{idempotency_key}:file:{idx}" if idempotency_key else None,
                                )
                                sent_any = sent_any or sent_f
                            except Exception as error:
                                logger.warning("Proactive file push on {} failed ({}): {}", channel_id, type(error).__name__, error)
                outcomes[channel_id] = ok or sent_any
            except Exception as error:
                logger.warning("Proactive push on {} failed ({})", channel_id, type(error).__name__)
                outcomes[channel_id] = False
        return outcomes


def bot_channel_tools(
    gateway: ChannelGateway,
    resolve_sendable_file: Callable[[str], Path],
    *,
    read_only: bool = False,
) -> FunctionToolset:
    tools = FunctionToolset(max_retries=2)

    @tools.tool
    def list_bot_channels(ctx: RunContext) -> list[dict]:
        """Inspect connected external messaging channels (such as WeChat iLink) and their status."""
        ctx.deps.check_binding()
        return [item.model_dump(mode="json") for item in gateway.list_health(offline=True)]

    if read_only:
        return tools

    @tools.tool
    async def push_channel_message(
        ctx: RunContext,
        text: str = Field(min_length=1, max_length=6000),
        artifact_or_file_refs: list[str] | None = None,
    ) -> dict:
        """Proactively push a message (and optional generated report/image artifacts) to the user's
        bound external messaging channels (e.g. WeChat).

        Note: If the current turn was ALREADY initiated by the user from WeChat, your normal final
        answer is automatically delivered back to WeChat — you do NOT need to call this tool unless
        pushing extra files or sending an explicit out-of-band notification.
        """
        ctx.deps.check_binding()
        resolved_files: list[Path] = []
        for ref in (artifact_or_file_refs or [])[:5]:
            try:
                resolved_files.append(resolve_sendable_file(ref))
            except UserError as error:
                raise ModelRetry(error.title) from error
        outcomes = await gateway.broadcast_proactive(
            text,
            files=resolved_files,
            idempotency_key=f"tool:{ctx.deps.run_id}:{hash(text) & 0xFFFFFFFF:08x}",
        )
        return {"delivered": outcomes, "file_count": len(resolved_files)}

    return tools
