"""Token-aware Harness compaction with durable recovery and unchanged usage accounting."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from httpx import TimeoutException
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelHTTPError,
    RetryModelRequest,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import ModelRequestContext
from pydantic_ai_harness.compaction import (
    FallbackCompaction,
    SlidingWindowCompaction,
    SummarizingCompaction,
    estimate_context_tokens,
    estimate_token_count,
)

from ..capabilities.context import AgentDependencies
from .models import AgentModelConfig
from .repository import AgentRepository


def context_overflow(error: BaseException) -> bool:
    if not isinstance(error, ModelHTTPError) or error.status_code not in {400, 413, 422}:
        return False
    # Classify only, never log provider response bodies (which can contain request contents).
    body = str(error.body).lower()
    return any(marker in body for marker in (
        "context_length_exceeded", "maximum context length", "context window", "too many tokens",
        "prompt is too long", "input tokens exceed",
    ))


class ManagedCompaction(AbstractCapability[AgentDependencies]):
    def __init__(self, config: AgentModelConfig, repository: AgentRepository,
                 persist: Callable[[str, list[ModelMessage]], None]) -> None:
        self.id = "managed_context"
        self.config, self.repository, self.persist = config, repository, persist
        self.near_budget_compacted = False
        self.overflow_retried = False
        self.retry_messages: list[ModelMessage] | None = None
        self.compactions = 0
        self.fallback = SlidingWindowCompaction(max_messages=1, keep_messages=8, receipts=True)
        self.strategy = FallbackCompaction(
            fallback_chain=[SummarizingCompaction(
                max_messages=1, keep_messages=8, keep_user_messages=True,
                keep_user_messages_max_chars=8000, receipts=True,
                model_settings={"max_tokens": 4096, "timeout": min(config.request_timeout, 45)},
                retries=0,
            ), self.fallback],
            fallback_on=(ModelAPIError, UsageLimitExceeded, UnexpectedModelBehavior, TimeoutError, TimeoutException),
        )

    def _report(self, ctx: RunContext[AgentDependencies], payload: dict) -> None:
        run_id = ctx.run_id or ctx.deps.run_id
        self.repository.update_run(run_id, context_usage=payload)
        self.repository.append_event(run_id, "context.updated", payload)

    async def compact(self, ctx: RunContext[AgentDependencies], messages: list[ModelMessage],
                      *, reason: str, deterministic: bool = False) -> list[ModelMessage]:
        before = estimate_token_count(messages)
        strategy = self.fallback if deterministic else self.strategy
        self.repository.append_event(ctx.run_id or ctx.deps.run_id, "context.compacting", {"reason": reason})
        compacted = await strategy.compact(list(messages), ctx)
        after = estimate_token_count(compacted)
        changed = after < before
        if not changed:
            compacted, after = messages, before
        else:
            self.compactions += 1
            ctx.messages[:] = compacted
            self.persist(ctx.run_id or ctx.deps.run_id, compacted)
        self.repository.append_event(ctx.run_id or ctx.deps.run_id, "context.compacted", {
            "reason": reason, "changed": changed, "before_tokens_estimate": before,
            "after_tokens_estimate": after, "compactions": self.compactions,
            "deterministic": deterministic, "usage_reset": False,
        })
        if changed:
            self._report(ctx, {
                "used_tokens_estimate": after, "window_tokens": self.config.context_window,
                "threshold": self.config.compaction_threshold, "compactions": self.compactions,
            })
        return compacted

    async def before_model_request(self, ctx: RunContext[AgentDependencies],
                                   request_context: ModelRequestContext) -> ModelRequestContext:
        messages = request_context.messages
        tokens = estimate_context_tokens(messages, model_request_parameters=request_context.model_request_parameters)
        usage = ctx.usage
        near_budget = max(usage.requests / self.config.max_requests,
                          usage.tool_calls / self.config.max_tool_calls,
                          usage.total_tokens / self.config.max_tokens) >= 0.75
        threshold = self.config.context_window * self.config.compaction_threshold
        if tokens >= threshold or (near_budget and not self.near_budget_compacted):
            if near_budget:
                self.near_budget_compacted = True
                ctx.enqueue(f"Run budget nearing its limit: {usage.requests}/{self.config.max_requests} requests, "
                            f"{usage.tool_calls}/{self.config.max_tool_calls} tools. Finish with evidence or a handoff; "
                            "context compaction does not reset these counters.")
            before = estimate_token_count(messages)
            messages = await self.compact(ctx, messages, reason="context_window" if tokens >= threshold else "run_budget")
            # Provider anchor predates compaction; subtract only known reclaimed text.
            tokens = max(estimate_token_count(messages), tokens - max(0, before - estimate_token_count(messages)))
        self._report(ctx, {
            "used_tokens_estimate": tokens, "window_tokens": self.config.context_window,
            "threshold": self.config.compaction_threshold, "compactions": self.compactions,
        })
        return replace(request_context, messages=messages)

    async def on_model_request_error(self, ctx: RunContext[AgentDependencies], *,
                                     request_context: ModelRequestContext, error: Exception) -> ModelResponse:
        if context_overflow(error) and not self.overflow_retried:
            self.overflow_retried = True
            before = estimate_token_count(request_context.messages)
            compacted = await self.compact(ctx, request_context.messages, reason="provider_context_limit", deterministic=True)
            if estimate_token_count(compacted) < before:
                # SDK retries rebuild from the logical request's original context; changing
                # only this failed attempt would resend the oversized history unchanged.
                self.retry_messages = list(compacted)
                raise RetryModelRequest() from error
        raise error

    async def prepare_model_request(self, ctx: RunContext[AgentDependencies],
                                    request_context: ModelRequestContext) -> ModelRequestContext:
        if self.retry_messages is not None:
            messages, self.retry_messages = self.retry_messages, None
            ctx.messages[:] = messages
            return replace(request_context, messages=messages)
        return request_context

    async def on_run_error(self, ctx: RunContext[AgentDependencies], *, error: BaseException):
        if isinstance(error, UsageLimitExceeded):
            # The quota is already exhausted: no further summarizer call or hidden usage reset.
            await self.compact(ctx, ctx.messages, reason="budget_exhausted", deterministic=True)
            self.persist(ctx.run_id or ctx.deps.run_id, ctx.messages)
            self.repository.append_event(ctx.run_id or ctx.deps.run_id, "context.checkpointed", {
                "reason": "budget_exhausted", "resumable": True, "usage_reset": False,
            })
        raise error
