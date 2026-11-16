from __future__ import annotations

import asyncio
from dataclasses import asdict

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import UserPromptPart

from ..core import now


class SubrunLifecycle(AbstractCapability):
    """Persist official Harness child runs under the same workspace and root budget."""

    def __init__(self, repository, parent: dict, check_binding):
        self.repository, self.parent, self.check_binding = repository, parent, check_binding

    async def before_run(self, ctx):
        self.check_binding()
        prompt = next((str(part.content) for message in reversed(ctx.messages)
                       for part in message.parts if isinstance(part, UserPromptPart)), "独立检查")
        run = self.repository.create_run(
            "subrun:" + ctx.run_id, {
                "id": ctx.run_id, "prompt": prompt,
                "conversation_id": self.parent["conversation_id"],
                "parent_run_id": self.parent["id"], "root_run_id": self.parent["root_run_id"],
                "observation_id": self.parent.get("observation_id"),
                "experiment_id": self.parent.get("experiment_id"),
                "context": self.parent.get("context", {}),
            }, self.parent["model_snapshot"],
        )
        self.repository.update_run(run["id"], status="running")
        self.repository.append_event(self.parent["id"], "subrun.created", {
            "child_run_id": run["id"], "parent_run_id": self.parent["id"], "status": "running",
            "prompt": prompt,
        })
        self.repository.append_event(self.parent["id"], "agui", {
            "type": "SUBAGENT_STARTED", "subagentRunId": run["id"], "name": prompt[:120],
        })

    async def after_run(self, ctx, *, result):
        usage = {key: value for key, value in asdict(result.usage).items()
                 if isinstance(value, (int, float, str, type(None)))}
        self.repository.update_run(ctx.run_id, status="completed", finished_at=now(), usage=usage,
                                   message=str(result.output)[:4000])
        self.repository.append_event(self.parent["id"], "subrun.finished", {
            "child_run_id": ctx.run_id, "status": "completed", "summary": str(result.output)[:4000],
        })
        self.repository.append_event(self.parent["id"], "agui", {
            "type": "SUBAGENT_FINISHED", "subagentRunId": ctx.run_id,
        })
        return result

    async def on_run_error(self, ctx, *, error):
        status = "cancelled" if isinstance(error, (asyncio.CancelledError, RunCancelled)) else "failed"
        self.repository.update_run(ctx.run_id, status=status, finished_at=now())
        self.repository.append_event(self.parent["id"], "subrun.finished", {
            "child_run_id": ctx.run_id, "status": status,
        })
        self.repository.append_event(self.parent["id"], "agui", {
            "type": "SUBAGENT_ERROR", "subagentRunId": ctx.run_id, "message": status,
        })
