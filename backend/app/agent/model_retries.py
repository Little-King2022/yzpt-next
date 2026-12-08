"""Retry provider requests independently of tool execution."""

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
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from ..capabilities.context import AgentDependencies
from .live_model import LiveModelAttempt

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
    def __init__(self, model: Model, preview: Callable[[], LiveModelAttempt] | None) -> None:
        super().__init__(model)
        self.preview = preview

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[CompletedStreamedResponse]:
        attempt = self.preview() if self.preview else None
        try:
            async with self.wrapped.request_stream(
                messages, model_settings, model_request_parameters, run_context,
            ) as stream:
                # The provider folds deltas into its response as usual. The transcript receives
                # them immediately, while the graph can only dispatch from a settled response.
                async for event in stream:
                    if attempt:
                        await attempt.receive(event)
                response = stream.get()
                self._check_complete(response)
        except BaseException:
            if attempt:
                attempt.settle(accepted=False)
            raise
        if attempt:
            attempt.settle(accepted=True)
        yield CompletedStreamedResponse(
            response, model_request_parameters=stream.model_request_parameters, replay_events=True,
        )

    def _check_complete(self, response: ModelResponse) -> None:
        from pydantic_ai.models.openai import OpenAIChatModel

        finish = (response.provider_details or {}).get("finish_reason")
        # Chat Completions can synthesize 'stop' without a terminal marker. Malformed
        # tool arguments at that boundary indicate an interrupted stream.
        missing_marker = isinstance(self.wrapped, OpenAIChatModel) and not finish
        malformed = any(isinstance(part, ToolCallPart) and isinstance(part.args, str)
                        and INVALID_JSON_KEY in part.args_as_dict() for part in response.parts)
        if response.state in {"incomplete", "interrupted"} or (
            malformed and (missing_marker or response.finish_reason == "length")
        ):
            raise IncompleteModelStream(self.model_name, "Incomplete response stream")


class ModelRequestRetries(AbstractCapability[AgentDependencies]):
    id = "transient_model_retries"

    def __init__(self, report: Callable[[str, dict], None], timeout: float,
                 preview: Callable[[], LiveModelAttempt] | None = None) -> None:
        self.report = report
        self.timeout = timeout
        self.preview = preview

    def get_wrapper_model(self, model: Model) -> Model:
        return CompleteResponseModel(model, self.preview)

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
