"""Asynchronous, non-blocking conversation naming with the run's own model configuration."""

from __future__ import annotations

import asyncio
from typing import Callable

from loguru import logger
from pydantic_ai import Agent
from pydantic_ai.exceptions import OutputTokenLimitExceeded
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from ..core import UserError
from .conversations import Conversations
from .models import AgentModelConfig

TITLE_INSTRUCTIONS = """Name this conversation for a task list. Output only the title.
Use the user's language (Chinese by default), at most 16 Chinese characters or 6 English words.
Name the concrete task or object (experiment, observation, trait, operation), not the dialogue.
No quotes, no trailing punctuation, no generic words such as 对话, 问题, 帮助, 任务."""

TITLE_OUTPUT_TOKENS = 1024
TITLE_RETRY_OUTPUT_TOKENS = 4096


def title_source_text(prompt: str, answer: str | None) -> str:
    excerpt = " ".join(prompt.split())[:1200]
    text = f"User request:\n{excerpt}"
    if answer:
        text += "\n\nAssistant result excerpt:\n" + " ".join(answer.split())[:600]
    return text


async def generate_title(model: Model, prompt: str, answer: str | None, timeout: float = 30) -> str:
    agent = Agent(model, instructions=TITLE_INSTRUCTIONS, output_type=str, name="title")
    source = title_source_text(prompt, answer)

    async def request_title(max_tokens: int) -> str:
        result = await agent.run(
            source,
            usage_limits=UsageLimits(request_limit=1, tool_calls_limit=0),
            model_settings={"max_tokens": max_tokens, "timeout": timeout},
        )
        # Plain-text output can still be returned when the provider truncates the response.
        if result.response.finish_reason == "length":
            raise OutputTokenLimitExceeded("Conversation title was truncated")
        return " ".join(result.output.split()).strip(" \"'“”‘’。.")[:60]

    async with asyncio.timeout(timeout):
        try:
            return await request_title(TITLE_OUTPUT_TOKENS)
        except OutputTokenLimitExceeded:
            return await request_title(TITLE_RETRY_OUTPUT_TOKENS)


class TitleService:
    """Schedule one title per conversation and workspace binding."""

    def __init__(self, conversations: Conversations, model_factory: Callable[[AgentModelConfig], Model]):
        self.conversations = conversations
        self.model_factory = model_factory
        self.pending: dict[tuple[str, str], asyncio.Task] = {}

    def schedule(self, run: dict, answer: str | None, *, force: bool = False) -> asyncio.Task | None:
        conversation_id = run["conversation_id"]
        ws = self.conversations.ws
        with ws.lock:
            key = (ws.epoch, conversation_id)
            if key in self.pending or (not force and run["workspace_epoch"] != ws.epoch):
                return None
            try:
                session = self.conversations.get(conversation_id)
            except UserError:
                return None
            source = session.get("title_source")
            if not force and source not in (None, "prompt"):
                return None
        manual_revision = session.get("updated_at") if source == "manual" else None
        task = asyncio.create_task(
            self._run(run, answer, workspace_epoch=key[0], manual_revision=manual_revision),
            name="title-" + conversation_id,
        )
        self.pending[key] = task
        task.add_done_callback(lambda _task: self.pending.pop(key, None))
        return task

    async def _run(self, run: dict, answer: str | None, *, workspace_epoch: str,
                   manual_revision: str | None) -> dict | None:
        try:
            config = AgentModelConfig.model_validate(run["model_snapshot"])
            title = await generate_title(self.model_factory(config), run["prompt"], answer,
                                         timeout=min(config.request_timeout, 45))
            return self.conversations.set_generated_title(
                run["conversation_id"], title, workspace_epoch=workspace_epoch,
                manual_revision=manual_revision,
            )
        except UserError as error:
            logger.info("Conversation title skipped ({})", error.code)
            return None
        except Exception as error:  # Naming is best-effort and never affects the task itself.
            logger.info("Conversation title skipped ({})", type(error).__name__)
            return None
