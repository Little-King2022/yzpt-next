"""Durable Job waits resolved by the Job service after publication."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Annotated, Literal

from loguru import logger
from pydantic import Field
from pydantic_ai import RunContext
from pydantic_ai.exceptions import CallDeferred, ModelRetry
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.toolsets import FunctionToolset

from ..capabilities.context import AgentDependencies
from ..core import UserError
from .repository import payload_hash

if TYPE_CHECKING:
    from .runtime import AgentRuntimeService

TERMINAL_JOB_STATES = {"succeeded", "failed", "cancelled"}
JOB_WAIT_GUIDE = (
    "For a submitted Job whose result is needed, report progress in the user's language and call "
    "await_jobs alone in the next tool call. This ends the turn and results automatically resume it. "
    "Use mode=all when all results are needed, or mode=any to resume on the first terminal result. "
    "Use read_job or read_cv_job for a single status check when needed. Never loop on status reads. "
    "On automatic continuation, use the saved Job results and continue the original task without resubmitting."
)


def _compact_job(job: dict) -> dict:
    result = job.get("result") or {}
    references = {key: value[:12] if isinstance(value, list) else value
                  for key, value in result.items()
                  if key in {"dataset_id", "dataset_ids", "artifact_ids", "measurement_ids", "algorithm_run_id",
                             "analysis_id", "report_id", "pointcloud_result_id", "regression_id"} and value}
    for key in ("cv_dataset", "candidate", "evaluation", "study"):
        if isinstance(record := result.get(key), dict) and record.get("id"):
            references[key + "_id"] = record["id"]
    summary = {}
    for source in (result, result.get("summary"), result.get("cv_dataset"), result.get("evaluation"), result.get("study")):
        if not isinstance(source, dict):
            continue
        for key in ("image_count", "object_count", "group_count", "test_images", "test_groups", "completed_epoch",
                    "elapsed_seconds", "all_failed", "count", "failed_count", "succeeded_count"):
            if isinstance(value := source.get(key), (int, float)):
                summary[key] = value
    compact = {"id": job["id"], "title": job["title"], "state": job["state"], "error_code": job.get("error_code"),
               "message": job["message"][:500], "summary": summary, "references": references}
    if job["state"] == "failed" and job.get("error_detail"):
        # The tail of a traceback names the failing call; the Agent diagnoses before resubmitting.
        compact["error_detail"] = str(job["error_detail"])[-1500:]
    return compact


class JobWatches:
    def __init__(self, runtime: AgentRuntimeService) -> None:
        self.runtime = runtime
        self.loop: asyncio.AbstractEventLoop | None = None

    def tools(self, prompt: str, references: list[dict]) -> FunctionToolset[AgentDependencies]:
        tools = FunctionToolset[AgentDependencies]()

        @tools.tool
        async def await_jobs(
            ctx: RunContext[AgentDependencies], job_ids: Annotated[list[str], Field(min_length=1, max_length=16)],
            mode: Literal["all", "any"] = "all",
        ) -> None:
            """End the turn and resume automatically after all or any of these accepted Jobs finish.
            Call alone, after reporting progress. Use real Job IDs from this conversation or task."""
            ctx.deps.check_binding()
            response = ctx.messages[-1]
            if isinstance(response, ModelResponse) and sum(isinstance(p, ToolCallPart) for p in response.parts) > 1:
                raise ModelRetry("请单独调用 await_jobs")
            job_ids = sorted(set(job_ids))
            known = {ref["id"] for ref in references if ref.get("type") == "job"}
            conversation = ctx.deps.conversation_id
            related = [item for item in self.runtime.repository.list_runs() if item["conversation_id"] == conversation]
            owners = {item["id"] for item in related}
            known.update(identifier for item in related for identifier in item.get("job_watch_job_ids", []))
            watched = []
            for identifier in job_ids:
                try:
                    job = ctx.deps.workspace.get("job", identifier)["data"]
                except UserError as error:
                    raise ModelRetry("请传入当前工作区中已受理的作业 ID") from error
                params = job.get("params") or {}
                if not (identifier in known or identifier in prompt or job.get("owner_run_id") in owners
                        or (ctx.deps.task_id and params.get("task_id") == ctx.deps.task_id)
                        or (ctx.deps.observation_id and params.get("observation_id") == ctx.deps.observation_id)):
                    raise ModelRetry("请选择当前会话或绑定任务依赖的作业")
                watched.append({"id": identifier, "title": job["title"]})
            raise CallDeferred({"jobs": watched, "mode": mode})

        return tools

    def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.reconcile()

    def stop(self) -> None:
        self.loop = None

    def notify(self, job: dict) -> None:
        loop = self.loop
        if loop and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._on_terminal, job["id"], job.get("workspace_epoch"))
            except RuntimeError:
                if not loop.is_closed():
                    raise

    def _on_terminal(self, job_id: str, epoch: str | None) -> None:
        if self.loop is not None and self.runtime.ws.path and epoch == self.runtime.ws.epoch:
            self.reconcile(job_id)

    def reconcile(self, job_id: str | None = None, *, run_id: str | None = None) -> None:
        runtime = self.runtime
        if self.loop is None or runtime.ws.path is None:
            return
        with runtime.ws.lock:
            runs = [runtime.repository.get_run(run_id)] if run_id else runtime.repository.job_watch_runs()
            for run in runs:
                try:
                    if run["status"] == "queued" and run.get("job_completion") and not job_id:
                        self._schedule(run)
                    elif run["status"] == "waiting_job" and run["id"] not in runtime.active:
                        watched = run.get("watched_jobs") or []
                        if watched and (job_id is None or any(item["id"] == job_id for item in watched)):
                            self._resume(run, watched)
                except UserError as error:
                    logger.warning("Job watch reconciliation skipped ({}) for run {}", error.code, run["id"])

    def _schedule(self, run: dict) -> None:
        if run["status"] == "queued" and run["id"] not in self.runtime.active:
            self.runtime._schedule(run, self.runtime._binding())

    def _resume(self, run: dict, watched: list[dict]) -> None:
        runtime = self.runtime
        jobs = [runtime.ws.get("job", ref["id"])["data"] for ref in watched]
        finished = [job for job in jobs if job["state"] in TERMINAL_JOB_STATES]
        mode = run["job_watch_mode"]
        if not finished or (mode == "all" and len(finished) != len(jobs)):
            return
        identifiers = [item["id"] for item in watched]
        request_id = "jobs-" + payload_hash({"run_id": run["id"], "job_ids": identifiers})
        control = runtime.repository.request_control(run["id"], request_id, "continue", {"job_ids": identifiers})
        if control.get("outcome") in {"superseded", "rejected"}:
            return
        completion = {
            "call_id": run["job_watch_call_id"], "mode": mode, "jobs": [_compact_job(job) for job in finished],
            "pending_job_ids": [job["id"] for job in jobs if job["state"] not in TERMINAL_JOB_STATES],
        }
        successor = runtime.repository.create_successor(run["id"], request_id, {"prompt": "", "job_completion": completion})
        self._schedule(successor)
