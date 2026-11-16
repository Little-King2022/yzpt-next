"""Asynchronous, non-blocking conversation naming with the run's own model configuration."""

from __future__ import annotations

import asyncio
from typing import Callable

from loguru import logger
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from .conversations import Conversations
from .models import AgentModelConfig

TITLE_INSTRUCTIONS = """Name this conversation for a task list. Output only the title.
Use the user's language (Chinese by default), at most 16 Chinese characters or 6 English words.
Name the concrete task or object (experiment, observation, trait, operation), not the dialogue.
No quotes, no trailing punctuation, no generic words such as 对话, 问题, 帮助, 任务."""


def title_source_text(prompt: str, answer: str | None) -> str:
    excerpt = " ".join(prompt.split())[:1200]
    text = f"User request:\n{excerpt}"
    if answer:
        text += "\n\nAssistant result excerpt:\n" + " ".join(answer.split())[:600]
    return text


async def generate_title(model: Model, prompt: str, answer: str | None, timeout: float = 30) -> str:
    agent = Agent(model, instructions=TITLE_INSTRUCTIONS, output_type=str, name="title")
    result = await asyncio.wait_for(agent.run(
        title_source_text(prompt, answer),
        usage_limits=UsageLimits(request_limit=1, tool_calls_limit=0),
        model_settings={"max_tokens": 64, "timeout": timeout},
    ), timeout)
    return " ".join(str(result.output).split()).strip(" \"'“”‘’。.")[:60]


class TitleService:
    """Schedules one title per conversation; manual titles are never overwritten."""

    def __init__(self, conversations: Conversations, model_factory: Callable[[AgentModelConfig], Model],
                 notify: Callable[[str, dict], None]):
        self.conversations = conversations
        self.model_factory = model_factory
        self.notify = notify
        self.pending: dict[str, asyncio.Task] = {}

    def should_name(self, session: dict, *, force: bool = False) -> bool:
        if session.get("title_source") == "manual":
            return False
        return force or session.get("title_source") in (None, "prompt")

    def schedule(self, run: dict, answer: str | None, *, force: bool = False) -> asyncio.Task | None:
        conversation_id = run["conversation_id"]
        try:
            session = self.conversations.get(conversation_id)
        except Exception:
            return None
        if not self.should_name(session, force=force) or conversation_id in self.pending:
            return None
        task = asyncio.create_task(self._run(run, answer), name="title-" + conversation_id)
        self.pending[conversation_id] = task
        task.add_done_callback(lambda _task: self.pending.pop(conversation_id, None))
        return task

    async def _run(self, run: dict, answer: str | None) -> dict | None:
        try:
            config = AgentModelConfig.model_validate(run["model_snapshot"])
            title = await generate_title(self.model_factory(config), run["prompt"], answer,
                                         timeout=min(config.request_timeout, 45))
            session = self.conversations.set_title(run["conversation_id"], title, "auto")
            if session:
                self.notify(run["id"], session)
            return session
        except Exception as error:  # Naming is best-effort and never affects the task itself.
            logger.info("Conversation title skipped ({})", type(error).__name__)
            return None
