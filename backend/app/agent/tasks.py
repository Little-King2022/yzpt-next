"""Task-oriented execution views derived from structured run events.

Each tool call is a task keyed by its stable ``toolCallId``; delegated sub-runs are child tasks of
the call that started them. Native execution output stays in separate stdout/stderr files and is
read page by page, never merged into one transcript.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..core import UserError, inside
from ..db import AgentRun, RunEvent, json_text
from .repository import AgentRepository, payload_hash

TaskStatus = Literal["running", "awaiting_approval", "succeeded", "failed", "cancelled"]
PREVIEW = 4000
TASK_EVENTS = ("tool.started", "tool.finished", "tool.failed", "subrun.created", "subrun.finished")


class TaskExecution(BaseModel):
    execution_id: str
    state: str | None = None
    exit_code: int | None = None
    interpreter: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    stdout_bytes: int = 0
    stderr_bytes: int = 0


class TaskView(BaseModel):
    id: str
    run_id: str
    parent_task_id: str | None = None
    child_run_id: str | None = None
    kind: Literal["tool", "subagent", "job"] = "tool"
    tool_name: str
    title: str = ""
    status: TaskStatus
    started_at: str | None = None
    finished_at: str | None = None
    input: Any = None
    output_preview: str | None = None
    error: str | None = None
    execution: TaskExecution | None = None
    job_id: str | None = None
    batch_id: str | None = None
    job_ids: list[str] = Field(default_factory=list)
    artifact_ids: list[str] = Field(default_factory=list)


class LogPage(BaseModel):
    stream: Literal["stdout", "stderr"]
    offset: int
    next_offset: int | None
    size_bytes: int
    text: str


class TaskBatchRequest(BaseModel):
    run_ids: list[str] = Field(max_length=200)
    versions: dict[str, str] = Field(default_factory=dict, max_length=200)


class TaskBatchRun(BaseModel):
    run_id: str
    version: str
    changed: bool
    tasks: list[TaskView] | None = None


class TaskBatchResponse(BaseModel):
    workspace_id: str
    workspace_epoch: str
    runs: list[TaskBatchRun]


class _TaskRecords:
    """The existing task reducer reads one immutable, batched database snapshot."""

    def __init__(self, runs: dict[str, dict], events: dict[str, list[dict]]) -> None:
        self.runs, self.events = runs, events

    def get_run(self, run_id: str) -> dict:
        if run_id not in self.runs:
            raise UserError("运行记录不存在", "agent_run_not_found", 404)
        return self.runs[run_id]

    def child_runs(self, run_id: str) -> list[dict]:
        return [run for run in self.runs.values() if run.get("parent_run_id") == run_id]

    def list_events(self, run_id: str, after: int = 0, limit: int = 1000, *,
                    event_types: tuple[str, ...] | None = None) -> list[dict]:
        return [event for event in self.events.get(run_id, []) if event["event_id"] > after
                and (event_types is None or event["type"] in event_types)][:limit]


def batch_tasks(repository: AgentRepository, request: TaskBatchRequest) -> TaskBatchResponse:
    ids = list(dict.fromkeys(request.run_ids))
    with repository.ws.lock:
        binding = repository.ws.binding()
        if not ids:
            return TaskBatchResponse(**{key: binding[key] for key in ("workspace_id", "workspace_epoch")},
                                     runs=[])
        with repository.ws.session() as session:
            session.connection().exec_driver_sql("BEGIN")
            runs = {row.id: row.data for row in session.scalars(select(AgentRun).where(or_(
                AgentRun.id.in_(ids), json_text(AgentRun.data, "parent_run_id").in_(ids),
            )))}
            for identifier in ids:
                run = runs.get(identifier)
                if (run is None or run.get("conversation_id") == "bot-heartbeat-internal"
                        or run.get("workspace_id") != binding["workspace_id"]):
                    raise UserError("运行记录不存在", "agent_run_not_found", 404)
            successors = {runs[identifier]["continuation_run_id"] for identifier in ids
                          if runs[identifier].get("continuation_run_id")}
            if successors - runs.keys():
                runs.update({row.id: row.data for row in session.scalars(
                    select(AgentRun).where(AgentRun.id.in_(successors - runs.keys())),
                )})
            targets = {identifier: [identifier] + [run["id"] for run in runs.values()
                        if run.get("parent_run_id") == identifier
                        and run.get("conversation_id") != "bot-heartbeat-internal"] for identifier in ids}
            all_targets = {target for items in targets.values() for target in items}
            revisions = {identifier: [count, cursor] for identifier, count, cursor in session.execute(
                select(RunEvent.run_id, func.count(), func.max(RunEvent.event_id)).where(
                    RunEvent.run_id.in_(all_targets), json_text(RunEvent.data, "type").in_(TASK_EVENTS),
                ).group_by(RunEvent.run_id),
            )}
            versions = {identifier: payload_hash({
                "version": 1, "workspace_id": binding["workspace_id"],
                "runs": [runs[target] for target in targets[identifier]],
                "events": {target: revisions.get(target, [0, 0]) for target in targets[identifier]},
                "successor": runs.get(runs[identifier].get("continuation_run_id")),
            }) for identifier in ids}
            changed = {identifier for identifier in ids if versions[identifier] != request.versions.get(identifier)}
            changed_targets = {target for identifier in changed for target in targets[identifier]}
            events: dict[str, list[dict]] = {}
            if changed_targets:
                for row in session.scalars(select(RunEvent).where(
                    RunEvent.run_id.in_(changed_targets), json_text(RunEvent.data, "type").in_(TASK_EVENTS),
                ).order_by(RunEvent.event_id)):
                    events.setdefault(row.run_id, []).append(row.data | {"event_id": row.event_id})
            source = _TaskRecords(runs, events)
    # Reduce the captured task records outside the workspace lock, just like display history.
    return TaskBatchResponse(
        workspace_id=binding["workspace_id"], workspace_epoch=binding["workspace_epoch"],
        runs=[TaskBatchRun(run_id=identifier, version=versions[identifier],
                          changed=identifier in changed,
                          tasks=run_tasks(source, identifier) if identifier in changed else None)
              for identifier in ids],
    )


def _preview(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= PREVIEW else text[:PREVIEW] + "…"


def _bounded(value: Any) -> Any:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return value if len(text) <= PREVIEW else _preview(text)


def _apply_output(task: TaskView, output: Any) -> None:
    task.output_preview = _preview(output)
    if not isinstance(output, dict):
        return
    data = output.get("data")
    if isinstance(data, dict) and data.get("kind") == "measurement_batch":
        task.batch_id = output.get("id")
        task.job_ids = [item["job_id"] for item in data.get("items", []) if item.get("job_id")]
    if output.get("status") == "invalid" and output.get("error_code") in {
        "invalid_openui", "invalid_a2ui", "invalid_classic_target",
    }:
        task.status, task.error = "failed", str(output.get("error") or "界面生成失败")[:2000]
    execution = output.get("execution")
    if isinstance(execution, dict) and execution.get("execution_id"):
        task.execution = TaskExecution(
            execution_id=execution["execution_id"], state=execution.get("state"),
            exit_code=execution.get("exit_code"), interpreter=execution.get("interpreter"),
            started_at=execution.get("started_at"), finished_at=execution.get("finished_at"),
            stdout_bytes=(execution.get("stdout") or {}).get("bytes", 0),
            stderr_bytes=(execution.get("stderr") or {}).get("bytes", 0),
        )
        if execution.get("state") not in (None, "succeeded"):
            task.status = "failed" if execution.get("state") != "cancelled" else "cancelled"
            task.error = execution.get("error") or f"exit {execution.get('exit_code')}"
    task.artifact_ids = [str(item) for item in output.get("artifact_ids", [])][:50]
    job = output.get("job") if isinstance(output.get("job"), dict) else output
    if isinstance(job, dict) and isinstance(job.get("id"), str) and "state" in job and "type" in job:
        task.job_id = job["id"]


def run_tasks(repository: AgentRepository | _TaskRecords, run_id: str) -> list[TaskView]:
    run = repository.get_run(run_id)
    if run.get("conversation_id") == "bot-heartbeat-internal":
        raise UserError("运行记录不存在", "agent_run_not_found", 404)
    children = [child for child in repository.child_runs(run_id)
                if child.get("conversation_id") != "bot-heartbeat-internal"]
    # A continuation chain shares one conversation task list; children are shown under parents.
    targets = [run_id] + [child["id"] for child in children]
    tasks: dict[str, TaskView] = {}
    order: list[str] = []
    for target in targets:
        cursor = 0
        while True:
            events = repository.list_events(target, after=cursor, limit=5000, event_types=TASK_EVENTS)
            if not events:
                break
            cursor = events[-1]["event_id"]
            for event in events:
                payload = event["payload"]
                call = payload.get("toolCallId")
                kind = event["type"]
                if kind == "tool.started" and call:
                    if call not in tasks:
                        order.append(call)
                        tasks[call] = TaskView(
                            id=call, run_id=target, tool_name=str(payload.get("toolName", "")),
                            status="running", started_at=event["at"],
                            input=_bounded(payload.get("input")),
                            parent_task_id=None,
                        )
                    elif payload.get("input") is not None:
                        tasks[call].input = _bounded(payload.get("input"))
                elif kind in ("tool.finished", "tool.failed") and call:
                    task = tasks.get(call)
                    if task is None:
                        order.append(call)
                        task = tasks[call] = TaskView(id=call, run_id=target,
                                                      tool_name=str(payload.get("toolName", "")),
                                                      status="running")
                    task.finished_at = event["at"]
                    if kind == "tool.failed":
                        task.status, task.error = "failed", str(payload.get("errorText", ""))[:2000]
                    else:
                        task.status = "succeeded"
                        if "output" in payload:
                            _apply_output(task, payload["output"])
                elif kind == "subrun.created" and payload.get("child_run_id"):
                    child = payload["child_run_id"]
                    delegate = next((tasks[item] for item in reversed(order)
                                     if tasks[item].tool_name.startswith("delegate")
                                     and tasks[item].child_run_id is None), None)
                    task_id = "subrun:" + child
                    order.append(task_id)
                    tasks[task_id] = TaskView(
                        id=task_id, run_id=target, child_run_id=child, kind="subagent",
                        tool_name="subagent", title=str(payload.get("prompt", ""))[:200],
                        status="running", started_at=event["at"],
                        parent_task_id=delegate.id if delegate else None,
                    )
                    if delegate:
                        delegate.child_run_id = child
                elif kind == "subrun.finished" and payload.get("child_run_id"):
                    task = tasks.get("subrun:" + payload["child_run_id"])
                    if task:
                        status = payload.get("status")
                        task.status = ("succeeded" if status == "completed" else
                                       "cancelled" if status == "cancelled" else "failed")
                        task.finished_at = event["at"]
                        if payload.get("summary"):
                            task.output_preview = _preview(payload["summary"])
    # Tools started by a child run belong to that child's sub-agent task.
    for task in tasks.values():
        if task.run_id != run_id and task.kind == "tool":
            task.parent_task_id = "subrun:" + task.run_id
    run_status = run["status"]
    # Calls that waited for the user: the successor run records the approved execution.
    pending = {item["tool_call_id"] for item in run.get("pending_approvals") or []}
    successor = {}
    if pending and run.get("continuation_run_id"):
        try:
            successor = repository.get_run(run["continuation_run_id"])
        except UserError as error:
            if error.code != "agent_run_not_found":
                raise
        if successor.get("conversation_id") == "bot-heartbeat-internal":
            successor = {}
    decisions = successor.get("approval_decisions") or {}
    for call in pending & tasks.keys():
        if run_status == "waiting_approval":
            tasks[call].status = "awaiting_approval"
        elif decisions.get(call):
            order.remove(call)
        else:
            tasks[call].status = "cancelled"
    if run_status in {"failed", "cancelled", "interrupted", "budget_exhausted", "paused"}:
        for task in tasks.values():
            if task.status == "running" and task.kind == "tool":
                task.status = "cancelled" if run_status != "failed" else "failed"
    return [tasks[item] for item in order]


def read_log(workspace, run_id: str, execution_id: str, stream: str, offset: int = 0,
             limit: int = 65536) -> LogPage:
    if stream not in ("stdout", "stderr"):
        raise UserError("日志流无效", "invalid_log_stream")
    if not all(char.isalnum() or char in "-_" for char in run_id + execution_id):
        raise UserError("执行编号无效", "invalid_execution_id")
    path = inside(workspace.require(), f"results/agent/{run_id}/{execution_id}/{stream}.log")
    if not path.is_file():
        raise UserError("执行日志不存在", "execution_log_not_found", 404)
    size = path.stat().st_size
    offset = max(0, min(offset, size))
    limit = max(1024, min(limit, 262144))
    with path.open("rb") as handle:
        handle.seek(offset)
        raw = handle.read(limit)
    # Do not split a UTF-8 sequence across pages.
    cut = len(raw)
    if offset + cut < size:
        while cut > 0 and (raw[cut - 1] & 0xC0) == 0x80:
            cut -= 1
        if cut > 0 and raw[cut - 1] >= 0xC0:
            cut -= 1
        cut = cut or len(raw)
    return LogPage(stream=stream, offset=offset,
                   next_offset=offset + cut if offset + cut < size else None,
                   size_bytes=size, text=raw[:cut].decode("utf-8", errors="replace"))
