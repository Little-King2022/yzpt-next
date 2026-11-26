"""Retry a provider request before releasing its response to the agent graph."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import httpx
import httpx2
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelConnectionError,
    ModelHTTPError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelRequestRejectedError,
    ModelRequestTimeout,
    ModelServerError,
    ModelTimeoutError,
    ModelUnavailableError,
    RetryModelRequest,
    UnexpectedModelBehavior,
)
from pydantic_ai.messages import INVALID_JSON_KEY, ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models import (
    CompletedStreamedResponse,
    Model,
    ModelRequestContext,
    ModelRequestParameters,
)
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from ..capabilities.context import AgentDependencies

MAX_RETRIES = 3
MAX_BACKOFF_SECONDS = 30.0


class IncompleteModelStream(ModelAPIError):
    """The stream ended without a usable complete response."""


def retry_reason(error: BaseException) -> str | None:
    if isinstance(error, (ModelQuotaExceededError, ModelRequestRejectedError)):
        return None
    if isinstance(error, ModelHTTPError):
        if error.status_code == 429:
            return "rate_limit"
        return "server_error" if 500 <= error.status_code < 600 else None
    if isinstance(error, (ModelTimeoutError, ModelRequestTimeout, TimeoutError,
                          httpx.TimeoutException, httpx2.TimeoutException)):
        return "timeout"
    if isinstance(error, (IncompleteModelStream, httpx.RemoteProtocolError, httpx2.RemoteProtocolError)):
        return "incomplete_stream"
    if isinstance(error, (ModelConnectionError, ConnectionError, httpx.NetworkError, httpx2.NetworkError)):
        return "connection"
    if isinstance(error, ModelRateLimitError):
        return "rate_limit"
    if isinstance(error, (ModelServerError, ModelUnavailableError)):
        return "server_error"
    if isinstance(error, UnexpectedModelBehavior) and error.message == (
        "Streamed response ended without content or tool calls"
    ):
        return "incomplete_stream"
    if isinstance(error, ModelAPIError):
        if error.message == 'Streamed response ended without a `finish_reason`':
            return "incomplete_stream"
        if error.in_stream and not (error.provider_error_code or error.provider_error_type):
            return "incomplete_stream"
    return None


class CompleteResponseModel(WrapperModel):
    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[CompletedStreamedResponse]:
        # The SDK can retry stream-open failures. Read to the end before handing it a stream,
        # so a failed attempt cannot publish transcript events or dispatch even one tool.
        async with self.wrapped.request_stream(
            messages, model_settings, model_request_parameters, run_context,
        ) as stream:
            events = [event async for event in stream]
            response = stream.get()
            finish = (response.provider_details or {}).get("finish_reason")
            malformed = any(isinstance(part, ToolCallPart) and isinstance(part.args, str)
                            and INVALID_JSON_KEY in part.args_as_dict() for part in response.parts)
            # Chat Completions synthesizes 'stop' when the server closes without a marker.
            # Keep accepting complete content from compatible endpoints that omit this field,
            # but a malformed call with no terminal marker is an incomplete response.
            missing_marker = isinstance(self.wrapped, OpenAIChatModel) and not finish
            if response.state in {"incomplete", "interrupted"} or (
                malformed and (missing_marker or response.finish_reason == "length")
            ):
                raise IncompleteModelStream(self.model_name, "Incomplete response stream")
        yield CompletedStreamedResponse(
            response, model_request_parameters=stream.model_request_parameters, replay_events=events,
        )


class ModelRequestRetries(AbstractCapability[AgentDependencies]):
    id = "transient_model_retries"

    def __init__(self, report: Callable[[str, dict], None], timeout: float) -> None:
        self.report = report
        self.timeout = timeout

    def get_wrapper_model(self, model: Model) -> Model:
        return CompleteResponseModel(model)

    async def prepare_model_request(
        self, ctx: RunContext[AgentDependencies], request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        # `timeout` is a transport timeout (a read-idle timeout for HTTP streams).
        # `request_timeout` would cap the duration of the entire response instead.
        settings = {"timeout": self.timeout, **(request_context.model_settings or {}), "max_retries": 0}
        return replace(request_context, model_settings=settings)

    async def on_model_request_error(
        self, ctx: RunContext[AgentDependencies], *, request_context: ModelRequestContext, error: Exception,
    ) -> ModelResponse:
        attempt = request_context.attempt
        reason = retry_reason(error)
        if reason is None or attempt > MAX_RETRIES:
            raise error
        backoff = 2 ** (attempt - 1) * random.uniform(0.5, 1.0)
        provider_wait = error.retry_after if isinstance(error, ModelAPIError) else None
        delay = min(MAX_BACKOFF_SECONDS, max(backoff, provider_wait or 0))
        self.report(ctx.run_id or ctx.deps.run_id, {
            "reason": reason, "retry": attempt, "max_retries": MAX_RETRIES, "delay_seconds": round(delay, 2),
        })
        await asyncio.sleep(delay)
        raise RetryModelRequest() from error
