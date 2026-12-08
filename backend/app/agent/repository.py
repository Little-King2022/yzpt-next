"""Workspace-scoped durable Agent records; commits precede subscription wakeups."""

from __future__ import annotations

import hashlib
import json
import re
from importlib.metadata import version

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core import UserError, now, uid
from app.db import (
    MODEL_FRAME_PENDING,
    AgentCheckpoint,
    AgentRun,
    ControlRequest,
    Entity,
    RunEvent,
    Workspace,
    json_text,
)


def payload_hash(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def visible_runs(runs: list[dict]) -> list[dict]:
    """Reduce root runs to the current transcript, retaining replaced runs for audit."""
    branch: list[dict] = []
    for run in sorted(runs, key=lambda item: (item["created_at"], item.get("archive_index", 0))):
        target = run.get("replaces_run_id")
        if target:
            for index, previous in enumerate(branch):
                if previous["id"] == target:
                    del branch[index:]
                    break
        branch.append(run)
    return branch


class AgentRepository:
    def __init__(self, workspace: Workspace):
        self.ws = workspace

    @staticmethod
    def _run(session: Session, run_id: str) -> AgentRun:
        run = session.get(AgentRun, run_id)
        if run is None:
            raise UserError("运行记录不存在", "agent_run_not_found", 404)
        return run

    def _mutable(self, row: AgentRun) -> None:
        if row.data["workspace_epoch"] != self.ws.epoch:
            raise UserError("运行所属项目上下文已失效", "workspace_changed", 409)

    def verify_workspace(self, run: dict) -> None:
        if run.get("workspace_id") != self.ws.binding()["workspace_id"]:
            raise UserError("运行所属项目上下文已失效", "workspace_changed", 409)

    def save_surface_submission(self, run_id: str, ui_surfaces: dict) -> dict:
        with self.ws.lock:
            workspace_id = self.ws.binding()["workspace_id"]
            with self.ws.session() as session:
                row = self._run(session, run_id)
                if row.data.get("workspace_id") != workspace_id:
                    raise UserError("运行所属项目上下文已失效", "workspace_changed", 409)
                row.data = row.data | {"ui_surfaces": ui_surfaces}
                return row.data

    @staticmethod
    def _session_record(session: Session, data: dict) -> None:
        row = session.get(Entity, data["conversation_id"])
        if row is not None and (row.kind != "agent_session" or row.deleted_at):
            raise UserError("会话编号冲突", "conversation_conflict", 409)
        stamp = now()
        if row is None:
            is_bot_main = data["conversation_id"] == "bot-main"
            is_internal = data["conversation_id"] == "bot-heartbeat-internal"
            title = "个人助理" if is_bot_main else " ".join(data["prompt"].split())[:32]
            row = Entity(
                id=data["conversation_id"],
                kind="agent_session",
                name=title,
                data={
                    "id": data["conversation_id"],
                    "title": title,
                    "current_run_id": data["id"],
                    "title_source": "manual" if (is_bot_main or is_internal) else "prompt",
                    "folder_id": None,
                    "pinned": is_bot_main,
                    **({"internal": True} if is_internal else {}),
                    "model_selection": data.get("model_selection"),
                    "created_at": stamp,
                    "updated_at": stamp,
                },
                created_at=stamp,
                updated_at=stamp,
            )
            session.add(row)
        elif not data.get("parent_run_id"):
            row.data = row.data | {"current_run_id": data["id"], "updated_at": stamp}
            row.updated_at = stamp

    @staticmethod
    def _session_record_exists(session: Session, conversation_id: str) -> None:
        row = session.get(Entity, conversation_id)
        if row is None or row.kind != "agent_session" or row.deleted_at:
            raise UserError("会话不存在", "conversation_not_found", 404)

    def _event(self, session: Session, row: AgentRun, event_type: str, payload: dict) -> dict:
        data = {
            "schema_version": 1,
            "at": now(),
            "workspace_id": row.data["workspace_id"],
            "run_id": row.id,
            "conversation_id": row.data["conversation_id"],
            "type": event_type,
            "payload": payload,
        }
        event = RunEvent(run_id=row.id, data=data)
        session.add(event)
        session.flush()
        return data | {"event_id": event.event_id}

    def create_run(self, request_id: str, payload: dict, model_snapshot: dict) -> dict:
        digest = payload_hash(
            {
                key: payload.get(key)
                for key in (
                    "prompt",
                    "conversation_id",
                    "observation_id",
                    "experiment_id",
                    "parent_run_id",
                    "root_run_id",
                )
            }
            | ({"references": payload["references"], "attachment_ids": payload["attachment_ids"]}
               if payload.get("references") or payload.get("attachment_ids") else {})
            | ({"model_selection": payload["model_selection"]} if payload.get("model_selection") else {})
            | ({"replaces_run_id": payload["replaces_run_id"]} if payload.get("replaces_run_id") else {})
            | ({"web_mode": payload["web_mode"]} if payload.get("web_mode", "off") != "off" else {})
        )
        with self.ws.session() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            existing = session.scalar(select(AgentRun).where(AgentRun.request_id == request_id))
            if existing:
                if existing.payload_hash != digest:
                    raise UserError("请求编号已用于不同任务", "request_conflict", 409)
                return existing.data
            conversation_id = payload.get("conversation_id")
            target = payload.get("replaces_run_id")
            if target and (not conversation_id or payload.get("parent_run_id")):
                raise UserError("重新生成需要原消息所属会话", "replay_conflict", 409)
            if conversation_id and not payload.get("parent_run_id"):
                roots = self.root_runs(conversation_id, session)
                branch = visible_runs(roots)
                if target and (not any(item["id"] == target for item in branch)
                               or any(item["status"] in {"queued", "running", "waiting_job"} for item in roots)):
                    raise UserError("原消息已更新或会话仍在运行", "replay_conflict", 409)
                if target:
                    branch = branch[:next(i for i, item in enumerate(branch) if item["id"] == target)]
                history_run_id = branch[-1]["id"] if branch else None
                if history_run_id and branch[-1]["status"] == "waiting_job":
                    waiting = self._run(session, history_run_id)
                    fields = {"status": "completed", "watched_jobs": [], "finished_at": now()}
                    waiting.data = waiting.data | fields
                    self._event(session, waiting, "agent.state_changed", fields)
            else:
                history_run_id = None
            identifier = payload.get("id") or uid()
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
                raise UserError("运行编号无效", "invalid_run_id")
            binding = self.ws.binding()
            data = {
                "id": identifier,
                "request_id": request_id,
                "conversation_id": payload.get("conversation_id") or uid(),
                "parent_run_id": payload.get("parent_run_id"),
                "root_run_id": payload.get("root_run_id") or identifier,
                "prompt": payload["prompt"],
                "status": "queued",
                "observation_id": payload.get("observation_id"),
                "experiment_id": payload.get("experiment_id"),
                "workspace_id": binding["workspace_id"],
                "workspace_epoch": self.ws.epoch,
                "context": payload.get("context", {}),
                "model_snapshot": model_snapshot,
                "model_selection": (
                    {"profile_id": model_snapshot["profile_id"], "model_id": model_snapshot["model_id"]}
                    if model_snapshot.get("profile_id") and model_snapshot.get("model_id") else None
                ),
                "created_at": now(),
                "finished_at": None,
                "error_code": None,
                "message": None,
                "continuation_run_id": None,
                "usage": {},
                "references": payload.get("resolved_references", []),
                "attachments": payload.get("attachments", []),
                "reasoning_effort": payload.get("reasoning_effort"),
                "web_mode": payload.get("web_mode", "off"),
                "history_run_id": history_run_id,
                "replaces_run_id": payload.get("replaces_run_id"),
                "task_id": payload.get("task_id"),
            }
            if "extra_dataset_revisions" in payload:
                data["extra_dataset_revisions"] = payload["extra_dataset_revisions"]
            session.add(
                AgentRun(
                    id=identifier,
                    request_id=request_id,
                    payload_hash=digest,
                    data=data,
                )
            )
            self._session_record(session, data)
            self._event(
                session,
                self._run(session, identifier),
                "agent.state_changed",
                {
                    "status": "queued",
                },
            )
            return data

    def root_runs(self, conversation_id: str, session: Session) -> list[dict]:
        return [row.data for row in session.scalars(select(AgentRun).where(
            json_text(AgentRun.data, "conversation_id") == conversation_id,
            json_text(AgentRun.data, "parent_run_id").is_(None),
        ))]

    def get_run(self, run_id: str) -> dict:
        with self.ws.session() as session:
            return self._run(session, run_id).data

    def owns(self, run_id: str | None = None, session_id: str | None = None) -> bool:
        """Whether this workspace holds the run or conversation (no error when it does not)."""
        if self.ws.path is None:
            return False
        with self.ws.session() as session:
            if run_id and session.get(AgentRun, run_id) is not None:
                return True
            if not session_id:
                return False
            row = session.get(Entity, session_id)
            if row is not None and row.kind == "agent_session" and not row.deleted_at:
                return True
            return session.scalar(select(AgentRun.id).where(
                json_text(AgentRun.data, "conversation_id") == session_id).limit(1)) is not None

    def conversation_runs(self, conversation_id: str) -> list[dict]:
        with self.ws.session() as session:
            return list(session.scalars(select(AgentRun.data).where(
                json_text(AgentRun.data, "conversation_id") == conversation_id,
            )))

    def child_runs(self, run_id: str) -> list[dict]:
        with self.ws.session() as session:
            return list(session.scalars(select(AgentRun.data).where(
                json_text(AgentRun.data, "parent_run_id") == run_id,
            )))

    def list_runs(self) -> list[dict]:
        with self.ws.session() as session:
            return [
                row.data for row in session.scalars(select(AgentRun))
                if row.data.get("conversation_id") != "bot-heartbeat-internal"
            ]

    def run_ids_in_root(self, root_run_id: str) -> set[str]:
        with self.ws.session() as session:
            return set(session.scalars(select(AgentRun.id).where(
                json_text(AgentRun.data, "root_run_id") == root_run_id,
            )))

    def job_watch_runs(self) -> list[dict]:
        with self.ws.session() as session:
            return [row.data for row in session.scalars(select(AgentRun).where(
                json_text(AgentRun.data, "status").in_(("waiting_job", "queued")),
            ))]

    def list_sessions(self) -> list[dict]:
        return [
            row["data"] for row in self.ws.list("agent_session")
            if not row["data"].get("internal")
        ]

    def conversation_model(self, conversation_id: str) -> dict | None:
        with self.ws.session() as session:
            row = session.get(Entity, conversation_id)
            if row is None or row.kind != "agent_session" or row.deleted_at:
                return None
            if selection := row.data.get("model_selection"):
                return selection
            # Existing conversations only recorded their model on each run.
            current = session.get(AgentRun, row.data["current_run_id"]) if row.data.get("current_run_id") else None
            return current.data.get("model_selection") if current else None

    def rename_session(self, session_id: str, title: str) -> dict:
        title = title.strip()
        if not title or len(title) > 120:
            raise UserError("会话名称无效", "invalid_session_title")
        with self.ws.session() as session:
            row = session.get(Entity, session_id)
            if row is None or row.kind != "agent_session" or row.deleted_at:
                raise UserError("会话不存在", "conversation_not_found", 404)
            row.data = row.data | {"title": title, "updated_at": now()}
            row.name, row.updated_at = title, now()
            return row.data

    def update_run(self, run_id: str, **fields) -> dict:
        with self.ws.session() as session:
            row = self._run(session, run_id)
            self._mutable(row)
            row.data = row.data | fields
            if "status" in fields:
                self._event(session, row, "agent.state_changed", fields)
            return row.data

    def append_event(self, run_id: str, event_type: str, payload: dict) -> dict:
        with self.ws.session() as session:
            row = self._run(session, run_id)
            self._mutable(row)
            return self._event(session, row, event_type, payload)

    def list_events(self, run_id: str, after: int = 0, limit: int = 1000,
                    *, event_types: tuple[str, ...] | None = None) -> list[dict]:
        with self.ws.session() as session:
            self._run(session, run_id)
            filters = [RunEvent.run_id == run_id, RunEvent.event_id > after]
            if event_types is not None:
                filters.append(json_text(RunEvent.data, "type").in_(event_types))
            rows = session.scalars(
                select(RunEvent)
                .where(*filters)
                .order_by(RunEvent.event_id)
                .limit(max(1, min(limit, 5000)))
            )
            return [row.data | {"event_id": row.event_id} for row in rows]

    def settle_model_frames(self, run_id: str, frames: list[dict]) -> None:
        with self.ws.session() as session:
            self._mutable(self._run(session, run_id))
            if frames:
                session.execute(update(RunEvent), [{
                    "event_id": frame["event_id"],
                    "data": {key: value for key, value in frame.items() if key != "event_id"},
                } for frame in frames])
            else:
                session.execute(delete(RunEvent).where(
                    RunEvent.run_id == run_id, RunEvent.data["type"].as_string() == MODEL_FRAME_PENDING,
                ))

    def save_messages(self, run_id: str, sdk_version: str, messages_json: str | list,
                      *, run_fields: dict | None = None) -> None:
        messages = (
            json.loads(messages_json) if isinstance(messages_json, (str, bytes)) else messages_json
        )
        if not isinstance(messages, list):
            raise UserError("会话快照格式无效", "invalid_checkpoint")
        with self.ws.session() as session:
            run = self._run(session, run_id)
            self._mutable(run)
            row = session.get(AgentCheckpoint, run_id)
            if row:
                row.sdk_version, row.data = sdk_version, messages
            else:
                session.add(AgentCheckpoint(run_id=run_id, sdk_version=sdk_version, data=messages))
            if run_fields:
                run.data = run.data | run_fields
                if "status" in run_fields:
                    self._event(session, run, "agent.state_changed", run_fields)

    def load_messages(self, run_id: str) -> list:
        with self.ws.session() as session:
            self._run(session, run_id)
            row = session.get(AgentCheckpoint, run_id)
            if row and row.sdk_version != "pydantic-ai/" + version("pydantic-ai-slim"):
                raise UserError(
                    "会话快照版本不兼容，历史记录已保留", "checkpoint_incompatible", 409
                )
            return row.data if row else []

    def history_source(self, run_id: str) -> tuple[dict, list[dict]]:
        """A failure before the first checkpoint must not erase earlier conversation context."""
        current = self.get_run(run_id)
        skipped: list[dict] = []
        seen = {run_id}
        while (current["status"] in {"failed", "cancelled", "interrupted"}
               and not current.get("imported") and not self.load_messages(current["id"])):
            previous_id = current.get("predecessor_run_id") or current.get("history_run_id")
            if not previous_id or previous_id in seen:
                break
            previous = self.get_run(previous_id)
            if (previous["conversation_id"] != current["conversation_id"]
                    or previous["workspace_id"] != current["workspace_id"]):
                raise UserError("会话检查点归属不一致，原始记录已保留", "agent_checkpoint_corrupt", 409)
            skipped.append(current)
            seen.add(previous_id)
            current = previous
        return current, list(reversed(skipped))

    def request_control(
        self, run_id: str, request_id: str, action: str, payload: dict | None = None
    ) -> dict:
        digest = payload_hash({"run_id": run_id, "action": action, "payload": payload or {}})
        with self.ws.session() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = self._run(session, run_id)
            existing = session.get(ControlRequest, request_id)
            if existing:
                if existing.payload_hash != digest:
                    raise UserError("控制请求编号冲突", "request_conflict", 409)
                return existing.data
            data = {
                "request_id": request_id,
                "run_id": run_id,
                "action": action,
                "status": "pending",
                "received_at": now(),
                "acknowledged_at": None,
                "outcome": None,
                "successor_run_id": None,
                "payload": payload or {},
            }
            session.add(
                ControlRequest(
                    request_id=request_id,
                    run_id=run_id,
                    payload_hash=digest,
                    data=data,
                )
            )
            if action == "cancel":
                for pending in session.scalars(
                    select(ControlRequest).where(
                        ControlRequest.run_id == run_id,
                    )
                ):
                    if (
                        pending.request_id != request_id
                        and pending.data["status"] == "pending"
                        and pending.data["action"] in {"pause", "continue", "input"}
                    ):
                        pending.data = pending.data | {
                            "status": "acknowledged",
                            "acknowledged_at": now(),
                            "outcome": "superseded",
                        }
                        self._event(session, row, "control.acknowledged", pending.data)
            self._event(session, row, "control.requested", data)
            return data

    def queue_input(self, run_id: str, request_id: str, prompt: str) -> dict:
        if not prompt.strip() or len(prompt) > 32000:
            raise UserError("补充内容无效", "invalid_agent_input")
        with self.ws.lock:
            run = self.get_run(run_id)
            if run["status"] not in {"queued", "running", "waiting_job"}:
                raise UserError("运行当前无法接收补充内容", "run_not_accepting_input", 409)
            return self.request_control(run_id, request_id, "input", {"prompt": prompt})

    def consume_inputs(self, run_id: str) -> list[dict]:
        with self.ws.session() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            run = self._run(session, run_id)
            self._mutable(run)
            rows = list(
                session.scalars(select(ControlRequest).where(ControlRequest.run_id == run_id))
            )
            if any(
                row.data["action"] == "cancel" and row.data["status"] == "pending" for row in rows
            ):
                return []
            inputs = []
            for row in sorted(rows, key=lambda item: item.data["received_at"]):
                if row.data["action"] != "input" or row.data["status"] != "pending":
                    continue
                item = {"request_id": row.request_id, "prompt": row.data["payload"]["prompt"]}
                inputs.append(item)
                row.data = row.data | {
                    "status": "acknowledged",
                    "outcome": "applied",
                    "acknowledged_at": now(),
                }
                self._event(session, run, "input.received", item)
                self._event(session, run, "control.acknowledged", row.data)
            return inputs

    def acknowledge_control(
        self,
        run_id: str,
        request_id: str,
        outcome: str = "applied",
        successor_run_id: str | None = None,
        state_changes: dict | None = None,
    ) -> dict:
        with self.ws.session() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            run = self._run(session, run_id)
            row = session.get(ControlRequest, request_id)
            if row is None or row.run_id != run_id:
                raise UserError("控制请求不存在", "control_not_found", 404)
            if row.data["status"] == "acknowledged":
                return row.data
            if state_changes:
                self._mutable(run)
                run.data = run.data | state_changes
                self._event(session, run, "agent.state_changed", state_changes)
            row.data = row.data | {
                "status": "acknowledged",
                "acknowledged_at": now(),
                "outcome": outcome,
                "successor_run_id": successor_run_id,
            }
            self._event(session, run, "control.acknowledged", row.data)
            return row.data

    def create_successor(
        self,
        run_id: str,
        request_id: str,
        payload: dict | None = None,
        model_snapshot: dict | None = None,
    ) -> dict:
        with self.ws.session() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            predecessor = self._run(session, run_id)
            control = session.get(ControlRequest, request_id)
            if control is None or control.run_id != run_id:
                raise UserError("控制请求不存在", "control_not_found", 404)
            if control.data["action"] not in {"continue", "input"}:
                raise UserError("控制请求不是继续运行", "control_conflict", 409)
            if control.data["outcome"] in {"superseded", "rejected"}:
                raise UserError("继续请求已被取消或取代", "control_superseded", 409)
            if control.data["status"] == "acknowledged" and control.data.get("successor_run_id"):
                return self._run(session, control.data["successor_run_id"]).data
            cancellation = next(
                (
                    item
                    for item in session.scalars(
                        select(ControlRequest).where(
                            ControlRequest.run_id == run_id,
                        )
                    )
                    if item.data["action"] == "cancel" and item.data["status"] == "pending"
                ),
                None,
            )
            if cancellation:
                raise UserError("运行正在取消，无法继续", "control_superseded", 409)
            self._session_record_exists(session, predecessor.data["conversation_id"])
            updates = payload or {}
            if updates.get("answer_continuation") and not predecessor.data.get("continuation_run_id"):
                branch = visible_runs(self.root_runs(predecessor.data["conversation_id"], session))
                if not branch or branch[-1]["id"] != run_id:
                    raise UserError("只能从会话中的最后一段回答继续", "run_not_resumable", 409)
            if predecessor.data.get("continuation_run_id"):
                successor = self._run(session, predecessor.data["continuation_run_id"])
            else:
                allowed = {
                    "paused",
                    "waiting_input",
                    "budget_exhausted",
                    "interrupted",
                    "failed",
                }
                if updates.get("answer_continuation"):
                    allowed |= {"completed", "cancelled"}
                    if not predecessor.data.get("archived_answer") and not session.get(AgentCheckpoint, run_id):
                        raise UserError("该回答没有可续写的上下文", "run_not_resumable", 409)
                if (decisions := updates.get("approval_decisions")) is not None:
                    pending = {item["tool_call_id"] for item in predecessor.data.get("pending_approvals", [])}
                    branch = visible_runs(self.root_runs(predecessor.data["conversation_id"], session))
                    if (predecessor.data["status"] != "waiting_approval" or set(decisions) != pending
                            or not branch or branch[-1]["id"] != run_id):
                        raise UserError("确认请求已失效", "approval_not_pending", 409)
                    allowed = {"waiting_approval"}
                if updates.get("job_completion") is not None:
                    allowed = {"waiting_job"}
                if predecessor.data["status"] not in allowed:
                    raise UserError("运行当前无法继续", "run_not_resumable", 409)
                identifier = uid()
                data = predecessor.data | {
                    "id": identifier,
                    "request_id": request_id,
                    "parent_run_id": predecessor.data.get("parent_run_id"),
                    "prompt": updates.get("prompt", predecessor.data["prompt"]),
                    "context": updates.get("context", predecessor.data["context"]),
                    "status": "queued",
                    "workspace_epoch": self.ws.epoch,
                    "model_snapshot": model_snapshot or predecessor.data["model_snapshot"],
                    "created_at": now(),
                    "finished_at": None,
                    "error_code": None,
                    "message": None,
                    "continuation_run_id": None,
                    "usage": {},
                    "predecessor_run_id": run_id,
                    "references": [],
                    "attachments": [],
                    "a2ui_surfaces": {},
                    "ui_surfaces": {},
                    "replaces_run_id": None,
                    "answer_continuation": bool(updates.get("answer_continuation")),
                    "system_continuation": bool(updates.get("system_continuation")),
                    "imported": False,
                    "archived_at": None,
                    "archived_answer": "",
                    "archived_attachments": [],
                    "archive_index": 0,
                    "provider_context_required": False,
                    "pending_approvals": [],
                    "approval_decisions": updates.get("approval_decisions"),
                    "job_completion": updates.get("job_completion"),
                    "watched_jobs": [],
                    "job_watch_call_id": None,
                    "job_watch_job_ids": [],
                    "job_watch_mode": None,
                }
                # Descendants resolve off-page bindings from the original root snapshot.
                data.pop("extra_dataset_revisions", None)
                successor = AgentRun(
                    id=identifier,
                    request_id=request_id,
                    payload_hash=payload_hash(updates),
                    predecessor_run_id=run_id,
                    data=data,
                )
                session.add(successor)
                self._session_record(session, data)
                checkpoint = session.get(AgentCheckpoint, run_id)
                if checkpoint:
                    session.add(
                        AgentCheckpoint(
                            run_id=identifier,
                            sdk_version=checkpoint.sdk_version,
                            data=checkpoint.data,
                        )
                    )
                predecessor.data = predecessor.data | {
                    "continuation_run_id": identifier,
                    "continued_at": now(),
                } | ({"status": "completed"} if updates.get("approval_decisions") is not None else {})
                if updates.get("job_completion") is not None:
                    predecessor.data = predecessor.data | {"status": "completed", "watched_jobs": []}
                self._event(
                    session,
                    predecessor,
                    "agent.continued",
                    {
                        "successor_run_id": identifier,
                    },
                )
            control.data = control.data | {
                "status": "acknowledged",
                "acknowledged_at": now(),
                "outcome": "applied",
                "successor_run_id": successor.id,
            }
            self._event(session, predecessor, "control.acknowledged", control.data)
            return successor.data
