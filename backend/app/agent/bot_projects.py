"""Cross-project inspection, conversation reading, and background Agent delegation for the Personal Bot.

Allows the global Personal Bot to:
1. Inventory all known breeding projects, experiments, observations, saved results, and conversations.
2. Read the transcript and artifacts of any Project Agent or CV Model Ops conversation.
3. Delegate concrete domain tasks to a Project Agent (reusing the open desktop runtime when it matches,
   or mounting an isolated background project runtime sharing CPU/GPU Job semaphores without switching
   the desktop's open project) or to the CV Model Ops Agent, with automatic completion callbacks.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger
from pydantic import BaseModel, Field
from pydantic_ai import BinaryContent, ModelRetry, RunContext, ToolReturn
from pydantic_ai.toolsets import FunctionToolset

from ..core import Access, Settings, UserError, now, same_file, sqlite_readonly_uri, uid
from ..db import Workspace
from ..jobs import Events, Jobs
from ..plots import Plots
from .attachments import render_preview
from .bot_scheduler import BotStateDB
from .models import AgentRunCreate
from .openui import SurfaceStore, activity_event, publish_program
from .openui_lang import ProgramBuilder, call
from .raster_preview import render_project_raster_preview

if TYPE_CHECKING:
    from .runtime import AgentRuntimeService

DelegationStatus = Literal[
    "queued", "running", "waiting_job", "waiting_approval", "waiting_input",
    "paused", "completed", "failed", "cancelled", "interrupted",
]


class BotDelegationView(BaseModel):
    id: str
    target_kind: Literal["project", "modelops"]
    project_path: str | None = None
    project_name: str
    workspace_id: str
    conversation_id: str
    task_id: str | None = None
    initial_run_id: str
    latest_run_id: str
    title: str | None = None
    goal: str
    status: DelegationStatus
    live_step: str | None = None
    summary: str | None = None
    error_message: str | None = None
    push_wechat: bool = True
    notified_status: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    created_at: str
    updated_at: str


@dataclass
class MountedProjectRuntime:
    path: Path
    workspace: Workspace
    events: Events
    jobs: Jobs
    plots: Plots
    runtime: AgentRuntimeService
    handoff_pending: bool = False


def _extract_assistant_answer(checkpoint_messages: list | None, fallback: str | None = None) -> str:
    if isinstance(checkpoint_messages, list):
        for msg in reversed(checkpoint_messages):
            if not isinstance(msg, dict) or msg.get("kind") != "response":
                continue
            texts = [
                str(part.get("content", "")).strip()
                for part in (msg.get("parts") or [])
                if isinstance(part, dict) and part.get("part_kind") == "text" and part.get("content")
            ]
            if texts:
                return "\n\n".join(texts)[:4000]
    return (fallback or "").strip()[:4000]


def known_project_paths(settings: Settings, open_workspace: Workspace | None, access: Access | None = None) -> list[Path]:
    candidates: list[Path] = []
    if open_workspace is not None and open_workspace.path is not None:
        candidates.append(open_workspace.path)
    state = settings.read()
    if last := state.get("last_workspace"):
        candidates.append(Path(last))
    for item in state.get("recent", []):
        if item:
            candidates.append(Path(item))
    if access is not None:
        candidates.extend(access.paths)
    unique: list[Path] = []
    for raw in candidates:
        try:
            resolved = raw.expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if not (resolved / "yzpt.db").is_file():
            continue
        if not any(same_file(resolved, existing) for existing in unique):
            unique.append(resolved)
    return unique


def summarize_project_db(path: Path, *, is_open: bool = False) -> dict[str, Any] | None:
    database = path / "yzpt.db"
    if not database.is_file():
        return None
    try:
        with sqlite3.connect(sqlite_readonly_uri(database), uri=True) as conn:
            proj = conn.execute(
                "SELECT id, name, code, data, updated_at FROM entity"
                " WHERE kind = 'project' AND deleted_at IS NULL LIMIT 1",
            ).fetchone()
            if not proj:
                return None
            proj_data = json.loads(proj[3]) if isinstance(proj[3], str) else (proj[3] or {})
            experiments = []
            for row in conn.execute(
                "SELECT id, name, code, data FROM entity"
                " WHERE kind = 'experiment' AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 20",
            ).fetchall():
                edata = json.loads(row[3]) if isinstance(row[3], str) else (row[3] or {})
                experiments.append({
                    "id": row[0],
                    "name": row[1],
                    "code": row[2] or "",
                    "crop": edata.get("crop", ""),
                })
            obs_count = conn.execute(
                "SELECT COUNT(*) FROM entity WHERE kind = 'observation' AND deleted_at IS NULL",
            ).fetchone()[0]
            session_count = conn.execute(
                "SELECT COUNT(*) FROM entity WHERE kind = 'agent_session' AND deleted_at IS NULL",
            ).fetchone()[0]
            running_jobs = conn.execute(
                "SELECT COUNT(*) FROM entity WHERE kind = 'job' AND deleted_at IS NULL"
                " AND json_extract(data, '$.state') IN ('queued', 'running')",
            ).fetchone()[0]
            return {
                "workspace_id": proj[0],
                "name": proj[1],
                "code": proj[2] or "",
                "path": str(path),
                "is_open": is_open,
                "region_code": proj_data.get("region_code", ""),
                "owner": proj_data.get("owner", ""),
                "updated_at": proj[4],
                "experiment_count": len(experiments),
                "observation_count": int(obs_count),
                "session_count": int(session_count),
                "active_job_count": int(running_jobs),
                "experiments": experiments,
            }
    except sqlite3.DatabaseError:
        return None


def inspect_project_detail_db(path: Path, *, is_open: bool = False) -> dict[str, Any]:
    database = path / "yzpt.db"
    if not database.is_file():
        raise UserError("未找到目标育种项目数据库", "not_workspace", 404)
    try:
        with sqlite3.connect(sqlite_readonly_uri(database), uri=True) as conn:
            base = summarize_project_db(path, is_open=is_open)
            if not base:
                raise UserError("项目数据库无法读取", "workspace_unreadable", 409)
            plot_counts = dict(
                conn.execute(
                    "SELECT observation_id, COUNT(*) FROM plot GROUP BY observation_id",
                ).fetchall()
            )
            datasets_by_obs: dict[str, list[dict[str, Any]]] = {}
            for drow in conn.execute(
                "SELECT id, parent_id, name, data FROM entity"
                " WHERE kind = 'dataset' AND deleted_at IS NULL ORDER BY created_at ASC",
            ).fetchall():
                ddata = json.loads(drow[3]) if isinstance(drow[3], str) else (drow[3] or {})
                dmeta = ddata.get("metadata") or {}
                ds_item: dict[str, Any] = {
                    "id": drow[0],
                    "name": drow[2],
                    "kind": ddata.get("kind"),
                }
                if dmeta.get("data_role"):
                    ds_item["data_role"] = dmeta["data_role"]
                datasets_by_obs.setdefault(drow[1] or "", []).append(ds_item)
            observations = []
            for row in conn.execute(
                "SELECT id, parent_id, name, code, data, updated_at FROM entity"
                " WHERE kind = 'observation' AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT 20",
            ).fetchall():
                odata = json.loads(row[4]) if isinstance(row[4], str) else (row[4] or {})
                obs_ds = datasets_by_obs.get(row[0], [])
                obs_item: dict[str, Any] = {
                    "id": row[0],
                    "experiment_id": row[1],
                    "name": row[2],
                    "observed_at": odata.get("observed_at", ""),
                    "plot_count": int(plot_counts.get(row[0], 0)),
                    "datasets": obs_ds[:8],
                }
                if row[3]:
                    obs_item["code"] = row[3]
                if odata.get("growth_stage"):
                    obs_item["growth_stage"] = odata["growth_stage"]
                observations.append(obs_item)
            jobs = []
            for (raw,) in conn.execute(
                "SELECT data FROM entity WHERE kind = 'job' AND deleted_at IS NULL"
                " ORDER BY created_at DESC LIMIT 5",
            ).fetchall():
                jdata = json.loads(raw) if isinstance(raw, str) else (raw or {})
                jobs.append({
                    "id": jdata.get("id"),
                    "title": jdata.get("title"),
                    "type": jdata.get("type"),
                    "state": jdata.get("state"),
                    "created_at": jdata.get("created_at"),
                })
            outcomes = []
            for row in conn.execute(
                "SELECT id, kind, name, data, created_at FROM entity"
                " WHERE kind IN ('measurement', 'analysis', 'report', 'selection_list', 'recipe')"
                " AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 6",
            ).fetchall():
                rdata = json.loads(row[3]) if isinstance(row[3], str) else (row[3] or {})
                out_item: dict[str, Any] = {
                    "id": row[0],
                    "kind": row[1],
                    "name": row[2] or rdata.get("title") or rdata.get("variable_id") or row[1],
                    "created_at": row[4],
                }
                if rdata.get("variable_id"):
                    out_item["variable_id"] = rdata["variable_id"]
                if rdata.get("observation_id"):
                    out_item["observation_id"] = rdata["observation_id"]
                outcomes.append(out_item)
            conversations = []
            for row in conn.execute(
                "SELECT id, name, data, updated_at FROM entity"
                " WHERE kind = 'agent_session' AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT 6",
            ).fetchall():
                sdata = json.loads(row[2]) if isinstance(row[2], str) else (row[2] or {})
                latest_status = None
                if cur_id := sdata.get("current_run_id"):
                    rrow = conn.execute("SELECT data FROM agent_run WHERE id = ?", (cur_id,)).fetchone()
                    if rrow:
                        run_obj = json.loads(rrow[0]) if isinstance(rrow[0], str) else (rrow[0] or {})
                        latest_status = run_obj.get("status")
                conversations.append({
                    "conversation_id": row[0],
                    "title": sdata.get("title") or row[1],
                    "updated_at": row[3],
                    "latest_status": latest_status,
                })
            return base | {
                "observations": observations,
                "recent_jobs": jobs,
                "recent_outcomes": outcomes,
                "conversations": conversations,
            }
    except sqlite3.DatabaseError as error:
        raise UserError("读取项目详情失败", "workspace_unreadable", 409) from error


def read_conversation_transcript_db(
    database: Path, conversation_id: str, *, limit_turns: int = 8,
) -> dict[str, Any]:
    if not database.is_file():
        raise UserError("目标工作区数据库不存在", "not_workspace", 404)
    limit_turns = max(1, min(limit_turns, 20))
    try:
        with sqlite3.connect(sqlite_readonly_uri(database), uri=True) as conn:
            srow = conn.execute(
                "SELECT name, data FROM entity WHERE id = ? AND kind = 'agent_session' AND deleted_at IS NULL",
                (conversation_id,),
            ).fetchone()
            if not srow:
                raise UserError("未找到指定任务会话", "conversation_not_found", 404)
            sdata = json.loads(srow[1]) if isinstance(srow[1], str) else (srow[1] or {})
            run_rows = conn.execute(
                "SELECT id, data FROM agent_run"
                " WHERE json_extract(data, '$.conversation_id') = ?"
                " AND json_extract(data, '$.parent_run_id') IS NULL"
                " ORDER BY json_extract(data, '$.created_at') ASC",
                (conversation_id,),
            ).fetchall()
            from .repository import visible_runs

            raw_runs = [json.loads(r[1]) if isinstance(r[1], str) else (r[1] or {}) for r in run_rows]
            branch = visible_runs(raw_runs)[-limit_turns:]
            turns = []
            for run in branch:
                chk = conn.execute(
                    "SELECT data FROM agent_checkpoint WHERE run_id = ?", (run["id"],),
                ).fetchone()
                chk_msgs = json.loads(chk[0]) if chk and isinstance(chk[0], str) else (chk[0] if chk else None)
                answer = _extract_assistant_answer(chk_msgs, run.get("message"))
                artifact_rows = conn.execute(
                    "SELECT id, name, data FROM entity WHERE kind = 'artifact' AND deleted_at IS NULL"
                    " AND json_extract(data, '$.run_id') = ?",
                    (run["id"],),
                ).fetchall()
                artifacts = []
                for arow in artifact_rows:
                    adata = json.loads(arow[2]) if isinstance(arow[2], str) else (arow[2] or {})
                    artifacts.append({
                        "id": arow[0],
                        "name": arow[1] or adata.get("name"),
                        "type": adata.get("type"),
                        "format": adata.get("format") or adata.get("kind"),
                    })
                ui_surfaces = [
                    {
                        "surface_id": s.get("surface_id") or key,
                        "title": s.get("title"),
                        "program": str(s.get("program") or "")[:6000],
                    }
                    for key, s in (run.get("ui_surfaces") or {}).items()
                    if isinstance(s, dict) and not s.get("deleted")
                ]
                turns.append({
                    "run_id": run["id"],
                    "prompt": str(run.get("prompt", ""))[:1000],
                    "status": run.get("status"),
                    "answer": answer,
                    "ui_surfaces": ui_surfaces,
                    "error_code": run.get("error_code"),
                    "watched_jobs": run.get("watched_jobs") or [],
                    "pending_approvals": [
                        {"tool_name": item.get("tool_name"), "metadata": item.get("metadata")}
                        for item in (run.get("pending_approvals") or [])
                    ],
                    "artifacts": artifacts,
                    "created_at": run.get("created_at"),
                    "finished_at": run.get("finished_at"),
                })
            return {
                "conversation_id": conversation_id,
                "title": sdata.get("title") or srow[0],
                "total_visible_turns": len(branch),
                "turns": turns,
            }
    except sqlite3.DatabaseError as error:
        raise UserError("读取任务会话失败", "workspace_unreadable", 409) from error


SettlementListener = Callable[[BotDelegationView, dict, str | None], None]


class BotDelegationManager:
    """Manages cross-project background runtimes and tracks delegated Agent tasks."""

    def __init__(
        self,
        settings: Settings,
        state_db: BotStateDB,
        open_runtime: AgentRuntimeService,
        modelops_runtime: AgentRuntimeService,
        root_jobs: Jobs,
        access: Access,
    ):
        self.settings = settings
        self.db = state_db
        self.open_runtime = open_runtime
        self.modelops_runtime = modelops_runtime
        self.root_jobs = root_jobs
        self.access = access
        self.mounted: dict[str, MountedProjectRuntime] = {}
        self.on_delegation_settled: SettlementListener | None = None
        self.on_change: Callable[[], None] | None = None

    def _notify_change(self) -> None:
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:
                pass

    def find_mounted(self, path: Path) -> MountedProjectRuntime | None:
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError, ValueError):
            return None
        for item in self.mounted.values():
            if same_file(item.path, resolved):
                return item
        return None

    def resolve_known_project(self, target: str | None) -> Path:
        known = known_project_paths(self.settings, self.open_runtime.ws, self.access)
        if not target:
            if self.open_runtime.ws.path is not None:
                return self.open_runtime.ws.path.resolve()
            raise UserError("当前未打开项目，请指定目标项目路径或名称", "project_unspecified", 422)
        candidate_str = target.strip()
        try:
            candidate_path = Path(candidate_str).expanduser()
            if candidate_path.is_absolute():
                resolved = candidate_path.resolve()
                for item in known:
                    if same_file(item, resolved):
                        return item
        except (OSError, RuntimeError, ValueError):
            pass
        # Match by exact or unambiguous project name / code among known projects.
        summaries = [s for p in known if (s := summarize_project_db(p))]
        exact = [
            Path(s["path"]) for s in summaries
            if s["name"] == candidate_str or s["code"] == candidate_str or s["workspace_id"] == candidate_str
        ]
        if len(exact) == 1:
            return exact[0]
        partial = [Path(s["path"]) for s in summaries if candidate_str.lower() in s["name"].lower()]
        if len(partial) == 1:
            return partial[0]
        if len(partial) > 1:
            names = "、".join(s["name"] for s in summaries if candidate_str.lower() in s["name"].lower())
            raise UserError(f"匹配到多个项目（{names}），请传入明确的项目路径", "project_ambiguous", 409)
        raise UserError("目标项目不在已知项目列表中，请先在桌面端打开一次或使用 create_project 创建", "project_unknown", 404)

    def _mount_background_project(self, path: Path) -> AgentRuntimeService:
        from .runtime import AgentRuntimeService
        from .script_tools import ScriptToolRegistry

        resolved = path.resolve()
        if self.open_runtime.ws.path is not None and same_file(resolved, self.open_runtime.ws.path):
            return self.open_runtime
        key = str(resolved)
        existing = self.mounted.get(key)
        if existing is not None and existing.workspace.path is not None:
            return existing.runtime

        ws = Workspace(self.settings)
        ws.connect(resolved)
        ws.migrate(existing=True)
        ws.reconcile_interrupted()
        ScriptToolRegistry(ws).migrate_filenames()
        ev = Events()
        jb = Jobs(ws, ev, share=self.root_jobs)
        pl = Plots(ws)
        rt = AgentRuntimeService(ws, self.settings, jb, self.access, pl)
        rt.model_factory = self.open_runtime.model_factory
        rt.on_run_settled = self.handle_runtime_settled
        rt.job_watches.start()
        self.mounted[key] = MountedProjectRuntime(resolved, ws, ev, jb, pl, rt)
        return rt

    def release_background_project(self, path: Path) -> None:
        """Release an idle background-mounted project, or mark an active one for seamless handoff."""
        resolved = path.resolve()
        target_key = next(
            (key for key, item in self.mounted.items() if same_file(item.path, resolved)),
            None,
        )
        if target_key is None:
            return
        mounted = self.mounted[target_key]
        active_jobs = [j for j in mounted.jobs.list() if j["state"] in {"queued", "running"}]
        if mounted.runtime.active or active_jobs:
            mounted.handoff_pending = True
            return
        mounted.runtime.job_watches.stop()
        mounted.jobs.shutdown()
        mounted.workspace.close()
        self.mounted.pop(target_key, None)

    def require_all_idle(self) -> None:
        for mounted in self.mounted.values():
            mounted.runtime.require_idle()
            mounted.jobs.require_idle()

    async def shutdown(self) -> None:
        items = list(self.mounted.values())
        self.mounted.clear()
        for item in items:
            await item.runtime.shutdown()
            await asyncio.to_thread(item.jobs.shutdown)
            item.workspace.close()

    def _save_delegation(self, item: BotDelegationView) -> BotDelegationView:
        with self.db.lock, self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO bot_delegation"
                "(id, conversation_id, target_kind, project_path, status, data, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    item.id, item.conversation_id, item.target_kind,
                    item.project_path, item.status, item.model_dump_json(), item.updated_at,
                ),
            )
        return item

    def enrich_delegation(self, item: BotDelegationView) -> BotDelegationView:
        """Populate live title, execution step, timestamps, and error state from target workspace DB."""
        db_path: Path | None = None
        if item.target_kind == "modelops":
            if self.modelops_runtime.ws.path is not None:
                db_path = self.modelops_runtime.ws.path / "yzpt.db"
            else:
                candidate = self.settings.directory / "modelops" / "yzpt.db"
                if candidate.is_file():
                    db_path = candidate
        elif item.project_path:
            candidate = Path(item.project_path) / "yzpt.db"
            if candidate.is_file():
                db_path = candidate
        if db_path is None or not db_path.is_file():
            return item

        try:
            with sqlite3.connect(sqlite_readonly_uri(db_path), uri=True) as conn:
                title = item.title
                srow = conn.execute(
                    "SELECT name, data FROM entity WHERE id = ? AND kind = 'agent_session' AND deleted_at IS NULL",
                    (item.conversation_id,),
                ).fetchone()
                if srow:
                    sdata = json.loads(srow[1]) if isinstance(srow[1], str) else (srow[1] or {})
                    raw_title = str(sdata.get("title") or srow[0] or "").strip()
                    if raw_title and raw_title != "新对话":
                        title = raw_title

                init_row = conn.execute(
                    "SELECT data FROM agent_run WHERE id = ?", (item.initial_run_id,),
                ).fetchone()
                started_at = item.started_at or item.created_at
                if init_row:
                    idata = json.loads(init_row[0]) if isinstance(init_row[0], str) else (init_row[0] or {})
                    started_at = str(idata.get("created_at") or started_at)

                latest_row = conn.execute(
                    "SELECT id, data FROM agent_run"
                    " WHERE json_extract(data, '$.conversation_id') = ?"
                    " AND json_extract(data, '$.parent_run_id') IS NULL"
                    " ORDER BY json_extract(data, '$.created_at') DESC LIMIT 1",
                    (item.conversation_id,),
                ).fetchone()
                if not latest_row:
                    return item.model_copy(update={"title": title, "started_at": started_at})

                rdata = json.loads(latest_row[1]) if isinstance(latest_row[1], str) else (latest_row[1] or {})
                live_status = rdata.get("status") or item.status
                finished_at = (
                    str(rdata.get("finished_at"))
                    if rdata.get("finished_at") and live_status not in {"queued", "running", "waiting_job"}
                    else None
                )
                error_msg = (
                    str(rdata.get("message") or "").strip()[:300] or None
                    if live_status in {"failed", "interrupted"}
                    else None
                )
                live_step: str | None = None
                if live_status == "waiting_approval":
                    approvals = rdata.get("pending_approvals") or []
                    tname = approvals[0].get("tool_name") if approvals and isinstance(approvals[0], dict) else None
                    live_step = f"等待人工确认 · {tname}" if tname else "等待人工确认"
                elif live_status == "waiting_input":
                    live_step = "等待补充输入"
                elif live_status == "waiting_job":
                    wjobs = rdata.get("watched_jobs") or []
                    if wjobs and isinstance(wjobs[0], dict):
                        jid = wjobs[0].get("id")
                        jtitle = str(wjobs[0].get("title") or "后台作业")
                        jrow = conn.execute(
                            "SELECT data FROM entity WHERE id = ? AND kind = 'job'", (jid,),
                        ).fetchone() if jid else None
                        if jrow:
                            jd = json.loads(jrow[0]) if isinstance(jrow[0], str) else (jrow[0] or {})
                            pct = int(round(min(1.0, max(0.0, float(jd.get("progress") or 0.0))) * 100))
                            jmsg = str(jd.get("message") or "").strip()
                            live_step = f"{jtitle} · {jmsg} ({pct}%)" if jmsg else f"{jtitle} ({pct}%)"
                        else:
                            live_step = f"等待作业 · {jtitle}"
                    else:
                        live_step = "等待后台作业完成"
                elif live_status in {"queued", "running"}:
                    plan = rdata.get("plan") or {}
                    pitems = plan.get("items") if isinstance(plan, dict) else None
                    if isinstance(pitems, list):
                        active_plan = next(
                            (p for p in pitems if isinstance(p, dict) and p.get("status") == "in_progress"),
                            None,
                        )
                        if active_plan:
                            live_step = str(active_plan.get("active_form") or active_plan.get("content") or "")[:120] or None
                    if not live_step:
                        chk = conn.execute(
                            "SELECT data FROM agent_checkpoint WHERE run_id = ?", (latest_row[0],),
                        ).fetchone()
                        if chk:
                            chk_msgs = json.loads(chk[0]) if isinstance(chk[0], str) else (chk[0] or [])
                            for m in reversed(chk_msgs if isinstance(chk_msgs, list) else []):
                                if not isinstance(m, dict):
                                    continue
                                for p in reversed(m.get("parts") or []):
                                    if isinstance(p, dict) and p.get("part_kind") == "tool-call" and p.get("tool_name"):
                                        live_step = f"调用工具 · {p['tool_name']}"
                                        break
                                if live_step:
                                    break
                    if not live_step:
                        live_step = "排队中…" if live_status == "queued" else "正在推理执行…"

                summary = item.summary
                if not summary and live_status == "completed":
                    chk = conn.execute(
                        "SELECT data FROM agent_checkpoint WHERE run_id = ?", (latest_row[0],),
                    ).fetchone()
                    chk_msgs = json.loads(chk[0]) if chk and isinstance(chk[0], str) else None
                    summary = _extract_assistant_answer(chk_msgs, rdata.get("message"))[:600] or None

                return item.model_copy(
                    update={
                        "latest_run_id": latest_row[0],
                        "title": title,
                        "status": live_status,
                        "live_step": live_step,
                        "summary": summary,
                        "error_message": error_msg,
                        "started_at": started_at,
                        "finished_at": finished_at,
                    }
                )
        except Exception:
            return item

    def list_delegations(self, *, status: str = "all", limit: int = 30) -> list[BotDelegationView]:
        limit = max(1, min(limit, 100))
        with self.db.lock, self.db.connect() as conn:
            if status in ("", "all"):
                rows = conn.execute(
                    "SELECT data FROM bot_delegation ORDER BY updated_at DESC LIMIT ?", (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT data FROM bot_delegation WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
        items = [self.enrich_delegation(BotDelegationView.model_validate_json(r[0])) for r in rows]
        if status == "active":
            return [
                i for i in items
                if i.status in {"queued", "running", "waiting_job", "waiting_approval", "waiting_input"}
            ]
        return items

    def get_delegation(self, delegation_id: str) -> BotDelegationView:
        with self.db.lock, self.db.connect() as conn:
            row = conn.execute("SELECT data FROM bot_delegation WHERE id = ?", (delegation_id,)).fetchone()
        if not row:
            raise UserError("委派记录不存在", "delegation_not_found", 404)
        return self.enrich_delegation(BotDelegationView.model_validate_json(row[0]))

    def find_by_conversation(self, conversation_id: str) -> BotDelegationView | None:
        with self.db.lock, self.db.connect() as conn:
            row = conn.execute(
                "SELECT data FROM bot_delegation WHERE conversation_id = ? ORDER BY updated_at DESC LIMIT 1",
                (conversation_id,),
            ).fetchone()
        return BotDelegationView.model_validate_json(row[0]) if row else None

    def delegate_project(
        self,
        *,
        project: str | None,
        goal: str,
        experiment_id: str | None = None,
        observation_id: str | None = None,
        conversation_id: str | None = None,
        push_wechat: bool = True,
    ) -> BotDelegationView:
        target_path = self.resolve_known_project(project)
        runtime = self._mount_background_project(target_path)
        proj = runtime.ws.list("project")[0]
        req_id = "bot-del-" + uid()
        run = runtime.create(
            AgentRunCreate(
                request_id=req_id,
                prompt=goal,
                conversation_id=conversation_id,
                experiment_id=experiment_id,
                observation_id=observation_id,
            )
        )
        stamp = now()
        view = BotDelegationView(
            id=uid(),
            target_kind="project",
            project_path=str(target_path),
            project_name=proj["name"],
            workspace_id=proj["id"],
            conversation_id=run["conversation_id"],
            initial_run_id=run["id"],
            latest_run_id=run["id"],
            goal=goal[:2000],
            status=run["status"],
            push_wechat=push_wechat,
            created_at=stamp,
            updated_at=stamp,
        )
        return self._save_delegation(view)

    def delegate_modelops(
        self,
        *,
        goal: str,
        task_id: str | None = None,
        new_task_name: str | None = None,
        new_task_type: Literal["detection", "instance_segmentation", "semantic_segmentation", "classification"] | None = None,
        conversation_id: str | None = None,
        push_wechat: bool = True,
    ) -> BotDelegationView:
        self.modelops_runtime.ws.ensure()
        resolved_task_id = task_id
        if not resolved_task_id and new_task_name:
            from ..cv.tasks import CvTaskCreate, create_task

            created_task = create_task(
                self.modelops_runtime.ws,
                CvTaskCreate(
                    name=new_task_name,
                    task_type=new_task_type or "detection",
                    origin={"source": "personal_bot", "note": goal[:500]},
                ),
            )
            resolved_task_id = created_task.id
        req_id = "bot-cv-" + uid()
        run = self.modelops_runtime.create(
            AgentRunCreate(
                request_id=req_id,
                prompt=goal,
                conversation_id=conversation_id,
                task_id=resolved_task_id,
            )
        )
        stamp = now()
        proj = self.modelops_runtime.ws.list("project")[0]
        view = BotDelegationView(
            id=uid(),
            target_kind="modelops",
            project_path=str(self.modelops_runtime.ws.require()),
            project_name="模型工坊",
            workspace_id=proj["id"],
            conversation_id=run["conversation_id"],
            task_id=resolved_task_id,
            initial_run_id=run["id"],
            latest_run_id=run["id"],
            goal=goal[:2000],
            status=run["status"],
            push_wechat=push_wechat,
            created_at=stamp,
            updated_at=stamp,
        )
        return self._save_delegation(view)

    def inspect_project_overview(self, project: str | None = None) -> dict:
        path = self.resolve_known_project(project)
        open_path = self.open_runtime.ws.path
        return inspect_project_detail_db(
            path, is_open=open_path is not None and same_file(path, open_path),
        )

    def read_task_conversation(
        self,
        conversation_id: str,
        *,
        project: str | None = None,
        target_kind: Literal["project", "modelops"] = "project",
        limit_turns: int = 8,
    ) -> dict:
        if target_kind == "modelops":
            self.modelops_runtime.ws.ensure()
            db_path = self.modelops_runtime.ws.require() / "yzpt.db"
        else:
            db_path = self.resolve_known_project(project) / "yzpt.db"
        return read_conversation_transcript_db(db_path, conversation_id, limit_turns=limit_turns)

    def cancel_delegation(self, delegation_id: str) -> BotDelegationView:
        item = self.get_delegation(delegation_id)
        runtime: AgentRuntimeService | None = None
        if item.target_kind == "modelops":
            runtime = self.modelops_runtime
        elif item.project_path:
            p = Path(item.project_path)
            if self.open_runtime.ws.path and same_file(p, self.open_runtime.ws.path):
                runtime = self.open_runtime
            elif str(p.resolve()) in self.mounted:
                runtime = self.mounted[str(p.resolve())].runtime
        if runtime is not None:
            try:
                runtime.control(item.latest_run_id, "bot-cancel-" + uid(), "cancel")
            except UserError:
                pass
        return self._save_delegation(item.model_copy(update={"status": "cancelled", "updated_at": now()}))

    def handle_runtime_settled(self, runtime: AgentRuntimeService, run: dict, answer: str | None) -> None:
        """Called whenever a root run on a Project or ModelOps runtime exits `_execute`."""
        if run.get("parent_run_id"):
            return
        status = run.get("status", "")
        delegation = self.find_by_conversation(run["conversation_id"])
        if delegation is not None:
            excerpt = (answer or run.get("message") or "").strip()[:1500] or None
            updated = self._save_delegation(
                delegation.model_copy(
                    update={
                        "latest_run_id": run["id"],
                        "status": status,
                        "summary": excerpt or delegation.summary,
                        "finished_at": run.get("finished_at") if status not in {"queued", "running", "waiting_job"} else None,
                        "updated_at": now(),
                    }
                )
            )
            self._notify_change()
            # Clean up background-mounted runtime if desktop took over the project (`handoff_pending`) and it is now idle.
            if runtime.ws.path is not None:
                mounted = self.find_mounted(runtime.ws.path)
                if mounted is not None and mounted.handoff_pending and status not in {"queued", "running", "waiting_job"}:
                    active_jobs = [j for j in mounted.jobs.list() if j["state"] in {"queued", "running"}]
                    if not mounted.runtime.active and not active_jobs:
                        key = str(mounted.path.resolve())
                        mounted.runtime.job_watches.stop()
                        mounted.jobs.shutdown()
                        mounted.workspace.close()
                        self.mounted.pop(key, None)

            # While waiting for background Jobs, let JobWatches automatically resume the Agent first.
            if status in {"queued", "running", "waiting_job"}:
                return
            notify_key = f"{run['id']}:{status}"
            if updated.notified_status == notify_key:
                return
            updated = self._save_delegation(updated.model_copy(update={"notified_status": notify_key}))
            if self.on_delegation_settled is not None:
                try:
                    self.on_delegation_settled(updated, run, answer)
                except Exception as error:
                    logger.warning("Bot delegation callback failed ({})", type(error).__name__)


def _publish_delegations_surface(
    bot_runtime: AgentRuntimeService | None,
    *,
    run_id: str,
    conversation_id: str,
    delegation_id: str,
) -> None:
    if bot_runtime is None or not run_id:
        return
    try:
        store = SurfaceStore(bot_runtime.repository)
        surfaces = store.load(run_id)
        surface_id = f"bot-del-{run_id[:20]}"
        existing_ids: list[str] = []
        if prev := surfaces.get(surface_id):
            for match in prev.program.splitlines():
                if "BotDelegations(" in match:
                    try:
                        start = match.index("[")
                        end = match.rindex("]") + 1
                        parsed_list = json.loads(match[start:end])
                        if isinstance(parsed_list, list):
                            existing_ids = [str(x) for x in parsed_list if x]
                    except Exception:
                        pass
        merged_ids = list(dict.fromkeys([*existing_ids, delegation_id]))
        builder = ProgramBuilder()
        dels = builder.add(call("BotDelegations", merged_ids), "dels")
        program = builder.build(call("Stack", [dels]))
        surface = publish_program(
            surfaces,
            surface_id=surface_id,
            program=program,
            title=None,
            run_id=run_id,
            conversation_id=conversation_id,
        )
        store.save(run_id, surfaces)
        bot_runtime._agui(run_id, activity_event(surface))
    except Exception as error:
        logger.warning("Failed to publish BotDelegations OpenUI surface ({}): {}", type(error).__name__, error)


def bot_project_tools(
    manager: BotDelegationManager,
    *,
    bot_runtime: AgentRuntimeService | None = None,
    resolve_sendable_file: Callable[[str], Path] | None = None,
    read_only: bool = False,
    vision: bool = False,
) -> FunctionToolset:
    tools = FunctionToolset(max_retries=2)

    @tools.tool
    def list_known_projects(ctx: RunContext) -> list[dict]:
        """List all known breeding projects (both open and recent closed projects) with experiment,
        observation, conversation, and active Job counts."""
        ctx.deps.check_binding()
        open_path = manager.open_runtime.ws.path
        results = []
        for path in known_project_paths(manager.settings, manager.open_runtime.ws, manager.access):
            is_open = open_path is not None and same_file(path, open_path)
            if info := summarize_project_db(path, is_open=is_open):
                results.append(info)
        return results

    @tools.tool
    def inspect_project_overview(ctx: RunContext, project: str | None = None) -> dict:
        """Inspect one breeding project's experiments, observations, plot/dataset counts, recent Jobs,
        saved measurements/analyses/reports, and recent Agent conversations.

        Pass `project` as a project path, name, or workspace_id from list_known_projects, or omit it
        to inspect the currently open project.
        """
        ctx.deps.check_binding()
        try:
            return manager.inspect_project_overview(project)
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    def read_task_conversation(
        ctx: RunContext,
        conversation_id: str,
        project: str | None = None,
        target_kind: Literal["project", "modelops"] = "project",
        limit_turns: int = Field(default=8, ge=1, le=20),
    ) -> dict:
        """Read the turns, answers, pending approvals, watched Jobs, and artifacts of any Project
        Agent conversation or CV Model Ops conversation."""
        ctx.deps.check_binding()
        try:
            return manager.read_task_conversation(
                conversation_id, project=project, target_kind=target_kind, limit_turns=limit_turns,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    def list_bot_delegations(ctx: RunContext, status: str = "all", limit: int = 20) -> list[dict]:
        """List tasks you have delegated to Project Agents or the CV Model Ops Agent."""
        ctx.deps.check_binding()
        return [item.model_dump(mode="json") for item in manager.list_delegations(status=status, limit=limit)]

    if vision:
        @tools.tool
        def view_project_image(
            ctx: RunContext,
            artifact_or_file_ref: str,
            max_side: int = Field(default=1024, ge=128, le=1600),
        ):
            """Visually inspect an exported preview image artifact ID or project image/raster file using
            multimodal vision."""
            ctx.deps.check_binding()
            if resolve_sendable_file is None:
                raise ModelRetry("当前环境未启用跨项目图像读取")
            try:
                path = resolve_sendable_file(artifact_or_file_ref)
            except UserError as error:
                raise ModelRetry(error.title) from error
            suffix = path.suffix.lower()
            if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
                pkind = "image"
            elif suffix in {".tif", ".tiff", ".img"}:
                pkind = "raster"
            else:
                raise ModelRetry("仅支持查看图像文件（jpg/png/webp/tif）")
            try:
                import io

                from PIL import Image

                png = render_preview(path, pkind, max_side)
                with Image.open(io.BytesIO(png)) as img:
                    buf = io.BytesIO()
                    img.convert("RGB").save(buf, format="JPEG", quality=85, optimize=True)
                    jpg = buf.getvalue()
            except Exception as error:
                raise ModelRetry("无法读取图像内容") from error
            return ToolReturn(
                return_value={"name": path.name, "max_side": max_side, "status": "image_loaded"},
                content=[f"{path.name} preview", BinaryContent(data=jpg, media_type="image/jpeg")],
            )

    if read_only:
        return tools

    @tools.tool
    def publish_project_deliverable(
        ctx: RunContext,
        artifact_or_file_ref: str,
    ) -> dict:
        """Bind a deliverable image/document generated inside a project (by `artifact_id` or project
        deliverable path) onto this Personal Bot turn so it is displayed in the Bot conversation and
        automatically delivered to WeChat along with your reply."""
        ctx.deps.check_binding()
        if resolve_sendable_file is None:
            raise ModelRetry("当前环境未启用跨项目成果解析")
        try:
            src_path = resolve_sendable_file(artifact_or_file_ref)
        except UserError as error:
            raise ModelRetry(error.title) from error
        import shutil

        from ..core import inside
        from .artifacts import register_file

        out_dir = inside(ctx.deps.workspace.require(), "results/deliverables")
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / src_path.name
        if dest.exists() and not same_file(dest, src_path):
            stem, ext = src_path.stem, src_path.suffix
            idx = 2
            while dest.exists():
                dest = out_dir / f"{stem}_{idx}{ext}"
                idx += 1
        if not dest.exists():
            shutil.copy2(src_path, dest)
        is_img = dest.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
        run_id = ctx.run_id or ctx.deps.run_id
        art = register_file(ctx.deps.workspace, run_id, dest, "image_preview" if is_img else "deliverable")
        return {
            "artifact_id": art["id"],
            "openui_image_src": f"artifact:{art['id']}" if is_img else None,
            "name": dest.name,
            "size_bytes": art["size_bytes"],
        }

    @tools.tool
    def export_project_raster_preview(
        ctx: RunContext,
        project: str | None = None,
        observation_id: str | None = None,
        dataset_id: str | None = None,
        data_role: str = "rgb",
        format: Literal["jpg", "png"] = "jpg",
        max_side: int = Field(default=1600, ge=256, le=3200),
        overlay_plots: bool = False,
    ) -> dict:
        """Directly render a crisp JPEG/PNG preview image from any known breeding project's saved
        observation/dataset (RGB orthomosaic, DSM, or vegetation index), automatically excluding
        binary 0/255 mask bands and registering it as a deliverable `image_preview` artifact on the
        current Bot run.

        - On WeChat `[微信消息]` turns: any preview artifact created in this turn is AUTOMATICALLY
          sent directly to the user's WeChat as a photo (`image_item`)! You do NOT need to delegate
          to the Project Agent, wrap in DOCX, or call `push_channel_message`.
        - On Desktop turns: pass `openui_image_src` (`"artifact:<artifact_id>"`) to `Image(src, desc)`
          inside `render_ui` so the user sees the preview inline in the conversation.
        """
        ctx.deps.check_binding()
        try:
            project_root = manager.resolve_known_project(project)
            run_id = ctx.run_id or ctx.deps.run_id
            return render_project_raster_preview(
                project_root,
                output_workspace=ctx.deps.workspace,
                run_id=run_id,
                observation_id=observation_id,
                dataset_id=dataset_id,
                data_role=data_role,
                image_format=format,
                max_side=max_side,
                overlay_plots=overlay_plots,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    async def delegate_project_task(
        ctx: RunContext,
        goal: str = Field(min_length=1, max_length=8000),
        project: str | None = None,
        experiment_id: str | None = None,
        observation_id: str | None = None,
        conversation_id: str | None = None,
        push_wechat: bool = True,
    ) -> dict:
        """Delegate a concrete breeding project task (data import, preprocessing, plot operations,
        phenotyping measurement, statistical analysis, screening, or report authoring) to that
        project's Agent.

        Runs asynchronously in the background without disrupting any other project open on desktop,
        and automatically publishes a live clickable sub-agent status card in the Bot conversation.
        When the Project Agent finishes (including waiting for any Jobs), fails, or needs approval,
        you will be automatically woken up with the outcome so you can report back to the user.
        """
        ctx.deps.check_binding()
        try:
            delegated = manager.delegate_project(
                project=project,
                goal=goal,
                experiment_id=experiment_id,
                observation_id=observation_id,
                conversation_id=conversation_id,
                push_wechat=push_wechat,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        manager._notify_change()
        _publish_delegations_surface(
            bot_runtime,
            run_id=ctx.run_id or ctx.deps.run_id,
            conversation_id=ctx.deps.conversation_id or "",
            delegation_id=delegated.id,
        )
        return delegated.model_dump(mode="json") | {
            "ui_published": True,
            "note": (
                "Delegated asynchronously and a live clickable sub-agent status card is already "
                "published in this turn. Briefly confirm to the user without recreating another card."
            ),
        }

    @tools.tool
    async def delegate_cv_task(
        ctx: RunContext,
        goal: str = Field(min_length=1, max_length=8000),
        task_id: str | None = None,
        new_task_name: str | None = None,
        new_task_type: Literal[
            "detection", "instance_segmentation", "semantic_segmentation", "classification"
        ] | None = None,
        conversation_id: str | None = None,
        push_wechat: bool = True,
    ) -> dict:
        """Delegate a computer-vision dataset/annotation/training/evaluation or ordinary image-series
        phenotyping task to the CV Model Ops Agent in 模型工坊. For image studies leave task_id and
        new_task_name empty; preserve the user's exact source/model/reference directories in the goal.
        Publishes a live clickable sub-agent card and automatically notifies you
        upon completion or approval gate."""
        ctx.deps.check_binding()
        try:
            delegated = manager.delegate_modelops(
                goal=goal,
                task_id=task_id,
                new_task_name=new_task_name,
                new_task_type=new_task_type,
                conversation_id=conversation_id,
                push_wechat=push_wechat,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        manager._notify_change()
        _publish_delegations_surface(
            bot_runtime,
            run_id=ctx.run_id or ctx.deps.run_id,
            conversation_id=ctx.deps.conversation_id or "",
            delegation_id=delegated.id,
        )
        return delegated.model_dump(mode="json") | {"ui_published": True}

    @tools.tool
    async def cancel_delegated_task(ctx: RunContext, delegation_id: str) -> dict:
        """Cancel an active delegated task and its exclusive Jobs."""
        ctx.deps.check_binding()
        try:
            return manager.cancel_delegation(delegation_id).model_dump(mode="json")
        except UserError as error:
            raise ModelRetry(error.title) from error

    return tools
