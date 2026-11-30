"""Persistent proactive scheduler and Heartbeat engine for the Personal Bot.

Supports:
- One-shot timers (`once`, via ISO timestamp or `delay_minutes`),
- Repeating intervals (`interval`, every N minutes),
- Standard 5-field cron expressions (`cron`, evaluated in local timezone),
- Periodic silent patrol (`HEARTBEAT.md`), which suppresses `HEARTBEAT_OK` no-ops so the main
  conversation and WeChat channel are only notified when actionable findings exist.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..core import UserError, now, uid
from .bot_soul import HEARTBEAT_OK_TOKEN, BotSoulStore

ScheduleKind = Literal["once", "interval", "cron"]
ScheduleStatus = Literal["idle", "running", "succeeded", "silent", "failed", "completed"]


def local_now() -> datetime:
    return datetime.now().astimezone()


def parse_iso_local(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_now().tzinfo)
    return dt.astimezone(local_now().tzinfo)


def _parse_cron_field(field: str, minimum: int, maximum: int, *, sunday_seven: bool = False) -> set[int]:
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            raise ValueError("empty cron segment")
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            step = int(step_str)
            if step <= 0:
                raise ValueError("cron step must be positive")
        else:
            base = part
        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            low_s, high_s = base.split("-", 1)
            start, end = int(low_s), int(high_s)
        else:
            val = int(base)
            if sunday_seven and val == 7:
                val = 0
            if not (minimum <= val <= maximum):
                raise ValueError(f"cron value {val} out of range {minimum}..{maximum}")
            values.add(val)
            continue
        if sunday_seven and end == 7:
            end = 7
        if start > end or start < minimum or end > (7 if sunday_seven else maximum):
            raise ValueError(f"cron range {start}-{end} invalid")
        for candidate in range(start, end + 1, step):
            values.add(0 if (sunday_seven and candidate == 7) else candidate)
    if not values:
        raise ValueError("empty cron field")
    return values


def validate_cron(expr: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    parts = expr.strip().split()
    if len(parts) != 5:
        raise UserError("Cron 表达式须为标准 5 段格式（分 时 日 月 周）", "invalid_cron", 422)
    try:
        minutes = _parse_cron_field(parts[0], 0, 59)
        hours = _parse_cron_field(parts[1], 0, 23)
        days = _parse_cron_field(parts[2], 1, 31)
        months = _parse_cron_field(parts[3], 1, 12)
        weekdays = _parse_cron_field(parts[4], 0, 6, sunday_seven=True)
    except ValueError as error:
        raise UserError(f"Cron 表达式无效：{expr}", "invalid_cron", 422) from error
    return minutes, hours, days, months, weekdays


def next_cron_occurrence(expr: str, after: datetime | None = None) -> datetime:
    minutes, hours, days, months, weekdays = validate_cron(expr)
    base = (after or local_now()).astimezone(local_now().tzinfo)
    candidate = base.replace(second=0, microsecond=0) + timedelta(minutes=1)
    # Search up to 4 years (covers leap-year Feb 29 schedules).
    limit = candidate + timedelta(days=366 * 4)
    while candidate < limit:
        if candidate.month not in months:
            if candidate.month == 12:
                candidate = candidate.replace(year=candidate.year + 1, month=1, day=1, hour=0, minute=0)
            else:
                candidate = candidate.replace(month=candidate.month + 1, day=1, hour=0, minute=0)
            continue
        cron_dow = (candidate.weekday() + 1) % 7  # Python Mon=0..Sun=6 -> Cron Sun=0..Sat=6
        if candidate.day not in days or cron_dow not in weekdays:
            candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if candidate.hour not in hours:
            candidate = (candidate + timedelta(hours=1)).replace(minute=0)
            continue
        if candidate.minute not in minutes:
            candidate += timedelta(minutes=1)
            continue
        return candidate
    raise UserError("Cron 表达式在未来四年内无匹配触发时间", "cron_unreachable", 422)


def in_quiet_hours(start_hm: str | None, end_hm: str | None, moment: datetime | None = None) -> bool:
    if not start_hm or not end_hm or start_hm == end_hm:
        return False
    current = (moment or local_now()).strftime("%H:%M")
    if start_hm < end_hm:
        return start_hm <= current < end_hm
    return current >= start_hm or current < end_hm


def is_heartbeat_ok(text: str | None) -> bool:
    if not text:
        return True
    cleaned = text.strip().strip("`*_ \t\r\n")
    return cleaned == HEARTBEAT_OK_TOKEN or cleaned.startswith(HEARTBEAT_OK_TOKEN + "\n") and len(cleaned) <= 24


class BotScheduleView(BaseModel):
    id: str
    title: str
    prompt: str
    kind: ScheduleKind
    run_at: str | None = None
    every_minutes: int | None = None
    cron_expr: str | None = None
    enabled: bool = True
    push_wechat: bool = True
    created_by: Literal["user", "bot"] = "user"
    created_at: str
    updated_at: str
    last_run_at: str | None = None
    next_run_at: str | None = None
    last_status: ScheduleStatus = "idle"
    last_run_id: str | None = None
    run_count: int = 0
    last_error: str | None = None


class BotScheduleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=8000)
    kind: ScheduleKind
    run_at: str | None = None
    delay_minutes: int | None = Field(default=None, ge=1, le=525600)
    every_minutes: int | None = Field(default=None, ge=1, le=43200)
    cron_expr: str | None = Field(default=None, max_length=120)
    enabled: bool = True
    push_wechat: bool = True


class BotScheduleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=120)
    prompt: str | None = Field(default=None, min_length=1, max_length=8000)
    run_at: str | None = None
    every_minutes: int | None = Field(default=None, ge=1, le=43200)
    cron_expr: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    push_wechat: bool | None = None


BotNotificationKind = Literal["proactive", "schedule", "delegation", "heartbeat", "wechat", "alert"]


class BotNotificationView(BaseModel):
    id: str
    run_id: str | None = None
    kind: BotNotificationKind
    title: str
    preview: str
    read: bool = False
    created_at: str


class BotHeartbeatState(BaseModel):
    last_checked_at: str | None = None
    last_status: Literal["idle", "running", "silent", "notified", "failed"] = "idle"
    last_run_id: str | None = None
    next_check_at: str | None = None


def _compute_next_run(
    kind: ScheduleKind,
    *,
    enabled: bool,
    run_at: str | None,
    every_minutes: int | None,
    cron_expr: str | None,
    reference: datetime | None = None,
) -> str | None:
    if not enabled:
        return None
    ref = reference or local_now()
    if kind == "once":
        if not run_at:
            raise UserError("单次计划必须指定触发时间", "schedule_missing_run_at", 422)
        try:
            target = parse_iso_local(run_at)
        except ValueError as error:
            raise UserError("触发时间格式无效，请使用 ISO 时间格式", "schedule_bad_run_at", 422) from error
        return target.astimezone(timezone.utc).isoformat()
    if kind == "interval":
        if not every_minutes or every_minutes < 1:
            raise UserError("周期计划必须指定间隔分钟数", "schedule_missing_interval", 422)
        return (ref + timedelta(minutes=every_minutes)).astimezone(timezone.utc).isoformat()
    if kind == "cron":
        if not cron_expr:
            raise UserError("Cron 计划必须指定 5 段表达式", "schedule_missing_cron", 422)
        return next_cron_occurrence(cron_expr, ref).astimezone(timezone.utc).isoformat()
    raise UserError("计划类型无效", "schedule_bad_kind", 422)


class BotStateDB:
    """Shared SQLite state database for Bot schedules, delegations, and proactive notifications."""

    def __init__(self, settings_directory: Path):
        self.root = settings_directory / "bot"
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "bot_state.db"
        self.lock = threading.RLock()
        with self.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS bot_schedule (
                    id TEXT PRIMARY KEY,
                    data TEXT NOT NULL,
                    enabled INTEGER NOT NULL,
                    next_run_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_bot_schedule_due
                    ON bot_schedule(enabled, next_run_at);

                CREATE TABLE IF NOT EXISTS bot_delegation (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    target_kind TEXT NOT NULL,
                    project_path TEXT,
                    status TEXT NOT NULL,
                    data TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_bot_delegation_conv
                    ON bot_delegation(conversation_id, status);

                CREATE TABLE IF NOT EXISTS bot_notification (
                    id TEXT PRIMARY KEY,
                    read INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_bot_notification_unread
                    ON bot_notification(read, created_at DESC);

                CREATE TABLE IF NOT EXISTS bot_kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
            """)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def get_kv(self, key: str) -> dict | None:
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT value FROM bot_kv WHERE key = ?", (key,)).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row[0])
            return data if isinstance(data, dict) else None
        except ValueError:
            return None

    def set_kv(self, key: str, value: dict) -> None:
        with self.lock, self.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO bot_kv(key, value) VALUES (?, ?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def add_notification(
        self,
        *,
        kind: BotNotificationKind,
        title: str,
        preview: str,
        run_id: str | None = None,
    ) -> BotNotificationView:
        stamp = now()
        item = BotNotificationView(
            id=uid(),
            run_id=run_id,
            kind=kind,
            title=title[:120],
            preview=" ".join(preview.split())[:280],
            read=False,
            created_at=stamp,
        )
        with self.lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO bot_notification(id, read, created_at, data) VALUES (?, 0, ?, ?)",
                (item.id, stamp, item.model_dump_json()),
            )
            conn.execute(
                """
                DELETE FROM bot_notification WHERE id IN (
                    SELECT id FROM bot_notification ORDER BY created_at DESC LIMIT -1 OFFSET 200
                )
                """
            )
        return item

    def list_notifications(self, *, unread_only: bool = False, limit: int = 50) -> list[BotNotificationView]:
        limit = max(1, min(limit, 200))
        with self.lock, self.connect() as conn:
            if unread_only:
                rows = conn.execute(
                    "SELECT data FROM bot_notification WHERE read = 0 ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT data FROM bot_notification ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [BotNotificationView.model_validate_json(r[0]) for r in rows]

    def unread_count(self) -> int:
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM bot_notification WHERE read = 0").fetchone()
        return int(row[0]) if row else 0

    def mark_notifications_read(self, notification_ids: list[str] | None = None) -> int:
        with self.lock, self.connect() as conn:
            if notification_ids:
                rows = conn.execute(
                    f"SELECT id, data FROM bot_notification WHERE id IN ({','.join('?' for _ in notification_ids)})",
                    notification_ids,
                ).fetchall()
            else:
                rows = conn.execute("SELECT id, data FROM bot_notification WHERE read = 0").fetchall()
            for identifier, raw in rows:
                view = BotNotificationView.model_validate_json(raw).model_copy(update={"read": True})
                conn.execute(
                    "UPDATE bot_notification SET read = 1, data = ? WHERE id = ?",
                    (view.model_dump_json(), identifier),
                )
            return len(rows)


TriggerCallback = Callable[[BotScheduleView], Awaitable[tuple[str | None, bool, str | None]]]
HeartbeatCallback = Callable[[], Awaitable[tuple[str | None, bool, str | None]]]


class BotScheduler:
    """Background async scheduler driving Bot timers, cron routines, and Heartbeat checks."""

    def __init__(self, state_db: BotStateDB, soul_store: BotSoulStore):
        self.db = state_db
        self.soul = soul_store
        self.on_schedule_due: TriggerCallback | None = None
        self.on_heartbeat_due: HeartbeatCallback | None = None
        self.on_change: Callable[[], None] | None = None
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._running = False
        self._heartbeat = BotHeartbeatState.model_validate(self.db.get_kv("heartbeat_state") or {})

    def heartbeat_state(self) -> BotHeartbeatState:
        cfg = self.soul.read_config()
        next_at = None
        if cfg.proactive_enabled and cfg.heartbeat_enabled:
            if self._heartbeat.last_checked_at:
                try:
                    last_dt = datetime.fromisoformat(self._heartbeat.last_checked_at)
                    next_at = (last_dt + timedelta(minutes=cfg.heartbeat_interval_minutes)).isoformat()
                except ValueError:
                    next_at = now()
            else:
                next_at = (datetime.now(timezone.utc) + timedelta(minutes=cfg.heartbeat_interval_minutes)).isoformat()
        return self._heartbeat.model_copy(update={"next_check_at": next_at})

    def _save_heartbeat(self, **updates) -> None:
        self._heartbeat = self._heartbeat.model_copy(update=updates)
        self.db.set_kv("heartbeat_state", self._heartbeat.model_dump(mode="json"))

    def list_schedules(self, *, include_disabled: bool = True) -> list[BotScheduleView]:
        with self.db.lock, self.db.connect() as conn:
            if include_disabled:
                rows = conn.execute("SELECT data FROM bot_schedule ORDER BY updated_at DESC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT data FROM bot_schedule WHERE enabled = 1 ORDER BY next_run_at ASC",
                ).fetchall()
        return [BotScheduleView.model_validate_json(r[0]) for r in rows]

    def get_schedule(self, schedule_id: str) -> BotScheduleView:
        with self.db.lock, self.db.connect() as conn:
            row = conn.execute("SELECT data FROM bot_schedule WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise UserError("定时计划不存在", "schedule_not_found", 404)
        return BotScheduleView.model_validate_json(row[0])

    def _write_schedule(self, item: BotScheduleView) -> BotScheduleView:
        with self.db.lock, self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO bot_schedule(id, data, enabled, next_run_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (item.id, item.model_dump_json(), int(item.enabled), item.next_run_at, item.updated_at),
            )
        if self._running:
            self._wake.set()
        if self.on_change:
            self.on_change()
        return item

    def create_schedule(
        self, body: BotScheduleCreate, *, created_by: Literal["user", "bot"] = "user",
    ) -> BotScheduleView:
        run_at = body.run_at
        if body.kind == "once" and not run_at and body.delay_minutes:
            run_at = (local_now() + timedelta(minutes=body.delay_minutes)).isoformat()
        next_run = _compute_next_run(
            body.kind,
            enabled=body.enabled,
            run_at=run_at,
            every_minutes=body.every_minutes,
            cron_expr=body.cron_expr,
        )
        stamp = now()
        item = BotScheduleView(
            id=uid(),
            title=" ".join(body.title.split()),
            prompt=body.prompt.strip(),
            kind=body.kind,
            run_at=run_at,
            every_minutes=body.every_minutes if body.kind == "interval" else None,
            cron_expr=body.cron_expr.strip() if body.kind == "cron" and body.cron_expr else None,
            enabled=body.enabled,
            push_wechat=body.push_wechat,
            created_by=created_by,
            created_at=stamp,
            updated_at=stamp,
            next_run_at=next_run,
        )
        return self._write_schedule(item)

    def update_schedule(self, schedule_id: str, body: BotScheduleUpdate) -> BotScheduleView:
        current = self.get_schedule(schedule_id)
        changes = body.model_dump(exclude_none=True)
        if "title" in changes:
            changes["title"] = " ".join(changes["title"].split())
        if "prompt" in changes:
            changes["prompt"] = changes["prompt"].strip()
        if "cron_expr" in changes and changes["cron_expr"]:
            changes["cron_expr"] = changes["cron_expr"].strip()
        merged = current.model_copy(update=changes | {"updated_at": now()})
        merged = merged.model_copy(
            update={
                "next_run_at": _compute_next_run(
                    merged.kind,
                    enabled=merged.enabled,
                    run_at=merged.run_at,
                    every_minutes=merged.every_minutes,
                    cron_expr=merged.cron_expr,
                )
            }
        )
        return self._write_schedule(merged)

    def delete_schedule(self, schedule_id: str) -> dict:
        self.get_schedule(schedule_id)
        with self.db.lock, self.db.connect() as conn:
            conn.execute("DELETE FROM bot_schedule WHERE id = ?", (schedule_id,))
        if self._running:
            self._wake.set()
        if self.on_change:
            self.on_change()
        return {"id": schedule_id, "deleted": True}

    async def trigger_now(self, schedule_id: str) -> BotScheduleView:
        item = self.get_schedule(schedule_id)
        await self._execute_schedule(item, manual=True)
        return self.get_schedule(schedule_id)

    async def trigger_heartbeat_now(self) -> BotHeartbeatState:
        await self._execute_heartbeat(force=True)
        return self.heartbeat_state()

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._reconcile_interrupted()
        self._wake = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="bot-scheduler")

    async def shutdown(self) -> None:
        self._running = False
        self._wake.set()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def _reconcile_interrupted(self) -> None:
        for item in self.list_schedules(include_disabled=True):
            if item.last_status == "running":
                next_run = _compute_next_run(
                    item.kind,
                    enabled=item.enabled,
                    run_at=item.run_at,
                    every_minutes=item.every_minutes,
                    cron_expr=item.cron_expr,
                ) if item.kind != "once" else item.next_run_at
                self._write_schedule(item.model_copy(update={"last_status": "idle", "next_run_at": next_run}))
        if self._heartbeat.last_status == "running":
            self._save_heartbeat(last_status="idle")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning("Bot scheduler tick failed ({})", type(error).__name__)
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=15.0)
            except TimeoutError:
                pass

    async def _tick(self) -> None:
        cfg = self.soul.read_config()
        if not cfg.proactive_enabled:
            return
        now_utc = datetime.now(timezone.utc).isoformat()
        due = [
            item for item in self.list_schedules(include_disabled=False)
            if item.next_run_at and item.next_run_at <= now_utc and item.last_status != "running"
        ]
        for item in due:
            if not self._running:
                return
            await self._execute_schedule(item, manual=False)
        if cfg.heartbeat_enabled and not in_quiet_hours(cfg.quiet_hours_start, cfg.quiet_hours_end):
            state = self.heartbeat_state()
            if state.next_check_at and state.next_check_at <= now_utc and state.last_status != "running":
                await self._execute_heartbeat(force=False)

    async def _execute_schedule(self, item: BotScheduleView, *, manual: bool) -> None:
        if self.on_schedule_due is None:
            return
        started = now()
        self._write_schedule(item.model_copy(update={"last_status": "running", "last_run_at": started}))
        run_id: str | None = None
        silent = False
        error_msg: str | None = None
        try:
            run_id, silent, error_msg = await self.on_schedule_due(item)
        except Exception as error:
            error_msg = str(error)[:300]
            logger.warning("Scheduled Bot task {} failed ({})", item.id, type(error).__name__)
        refreshed = self.get_schedule(item.id)
        if not manual and refreshed.kind == "once":
            enabled = False
            next_run = None
            status: ScheduleStatus = "failed" if error_msg else "completed"
        else:
            enabled = refreshed.enabled
            next_run = _compute_next_run(
                refreshed.kind,
                enabled=enabled,
                run_at=refreshed.run_at,
                every_minutes=refreshed.every_minutes,
                cron_expr=refreshed.cron_expr,
                reference=local_now(),
            ) if enabled and refreshed.kind != "once" else refreshed.next_run_at
            status = "failed" if error_msg else ("silent" if silent else "succeeded")
        self._write_schedule(
            refreshed.model_copy(
                update={
                    "enabled": enabled,
                    "next_run_at": next_run,
                    "last_status": status,
                    "last_run_id": run_id,
                    "run_count": refreshed.run_count + 1,
                    "last_error": error_msg,
                    "updated_at": now(),
                }
            )
        )

    async def _execute_heartbeat(self, *, force: bool) -> None:
        if self.on_heartbeat_due is None:
            return
        if not force:
            cfg = self.soul.read_config()
            if not (cfg.proactive_enabled and cfg.heartbeat_enabled):
                return
        self._save_heartbeat(last_status="running", last_checked_at=now())
        try:
            run_id, silent, error_msg = await self.on_heartbeat_due()
        except Exception as error:
            self._save_heartbeat(last_status="failed", last_checked_at=now())
            logger.warning("Bot heartbeat failed ({})", type(error).__name__)
            if self.on_change:
                self.on_change()
            return
        status = "failed" if error_msg else ("silent" if silent else "notified")
        self._save_heartbeat(last_status=status, last_checked_at=now(), last_run_id=run_id)
        if self.on_change:
            self.on_change()


def bot_schedule_tools(scheduler: BotScheduler, *, read_only: bool = False) -> FunctionToolset:
    tools = FunctionToolset(max_retries=2)

    @tools.tool
    def list_bot_schedules(ctx: RunContext, include_disabled: bool = False) -> list[dict]:
        """List proactive Bot timers and cron schedules."""
        ctx.deps.check_binding()
        return [item.model_dump(mode="json") for item in scheduler.list_schedules(include_disabled=include_disabled)]

    if read_only:
        return tools

    @tools.tool
    def create_bot_schedule(
        ctx: RunContext,
        title: str = Field(min_length=1, max_length=120),
        prompt: str = Field(min_length=1, max_length=8000),
        kind: ScheduleKind = "once",
        delay_minutes: int | None = Field(default=None, ge=1, le=525600),
        run_at: str | None = None,
        every_minutes: int | None = Field(default=None, ge=1, le=43200),
        cron_expr: str | None = None,
        push_wechat: bool = True,
    ) -> dict:
        """Create a proactive Bot schedule that will automatically wake you up at the scheduled time.

        - kind='once': pass delay_minutes (e.g. 30 for in 30 minutes) OR run_at (ISO local time).
        - kind='interval': pass every_minutes (e.g. 120 for every 2 hours).
        - kind='cron': pass standard 5-field cron_expr in local time (e.g. '0 9 * * *' for daily 09:00).
        prompt should clearly state what you need to check, execute, or remind the user about when woken.
        """
        ctx.deps.check_binding()
        try:
            created = scheduler.create_schedule(
                BotScheduleCreate(
                    title=title,
                    prompt=prompt,
                    kind=kind,
                    delay_minutes=delay_minutes,
                    run_at=run_at,
                    every_minutes=every_minutes,
                    cron_expr=cron_expr,
                    push_wechat=push_wechat,
                ),
                created_by="bot",
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        return created.model_dump(mode="json")

    @tools.tool
    def update_bot_schedule(
        ctx: RunContext,
        schedule_id: str,
        title: str | None = None,
        prompt: str | None = None,
        enabled: bool | None = None,
        every_minutes: int | None = None,
        cron_expr: str | None = None,
        run_at: str | None = None,
        push_wechat: bool | None = None,
    ) -> dict:
        """Enable, pause, or edit an existing proactive Bot schedule."""
        ctx.deps.check_binding()
        try:
            updated = scheduler.update_schedule(
                schedule_id,
                BotScheduleUpdate(
                    title=title,
                    prompt=prompt,
                    enabled=enabled,
                    every_minutes=every_minutes,
                    cron_expr=cron_expr,
                    run_at=run_at,
                    push_wechat=push_wechat,
                ),
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        return updated.model_dump(mode="json")

    @tools.tool
    def delete_bot_schedule(ctx: RunContext, schedule_id: str) -> dict:
        """Delete a proactive Bot schedule."""
        ctx.deps.check_binding()
        try:
            return scheduler.delete_schedule(schedule_id)
        except UserError as error:
            raise ModelRetry(error.title) from error

    return tools
