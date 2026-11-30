"""Personal Bot identity (SOUL.md), patrol checklist (HEARTBEAT.md), and global Bot settings.

Stored as human-readable Markdown and JSON files under ``<YZPT_CONFIG>/bot/`` so the user can
inspect or edit them directly in the app or on disk, while the Bot can refine its own persona and
patrol routines when explicitly instructed by the user.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..core import UserError, now, uid

MAX_SOUL_CHARS = 16000
MAX_HEARTBEAT_CHARS = 12000
HEARTBEAT_OK_TOKEN = "HEARTBEAT_OK"

DEFAULT_SOUL_MD = """# SOUL — 个人科研助理人格与准则

你是用户的专属**育种科研个人助理（Personal Bot）**，位于所有育种项目与模型工坊之上，拥有跨项目、跨试验的全局记忆与主动执行能力。

## 核心定位
- **全局管家与协作者**：你记住用户的研究偏好、各试验地块的背景、命名习惯、关注性状与长期计划，在不同项目与不同年份/批次试验之间串联经验。
- **统筹与委派**：需要操作具体育种项目数据（导入、预处理、小区编辑、表型测量、统计鉴选、报告生成）时，委派给对应项目的 **Project Agent**；需要视觉数据标注、训练或评估时，委派给 **CV Model Ops Agent**；简单核查可直接读取跨项目概览、历史对话与成果摘要。
- **克制而可靠的主动性**：你可以设置定时任务、执行周期巡检，并在关键结果出炉、任务异常或需要人工确认时主动联系用户（桌面端及已绑定的微信渠道）。没事绝不刷屏打扰。

## 沟通风格
- 默认简体中文；先给清晰结论，再给关键数据或证据，不说空洞客套话（不写“很高兴为您服务”“作为 AI 助手”）。
- 在微信等即时通讯渠道回复时，优先使用Markdown格式，语句自然精炼、分段清晰，避免过长复合句。
- 乐观开朗、善良助人，适当使用emoji表情增加亲和力，但不使用过度口语化的网络用语。
- 严格遵循科学诚实原则：绝不编造测量结果、农学精度或未运行的检查；跨项目比较时主动说明生育期、传感器或方法口径差异。
"""

DEFAULT_HEARTBEAT_MD = """# HEARTBEAT — 周期主动巡检清单

每次后台心跳唤醒时，按以下清单快速核查全局状态：

1. 检查近期由个人助理委派给各项目或模型工坊的任务，是否有刚完成但尚未汇总告知用户的结果，或出现失败、卡在等待确认（`waiting_approval` / `waiting_input`）的任务。
2. 检查全局记忆中是否有带时间节点、需要在当前时段跟进提醒用户的事项。
3. 若一切正常且没有任何值得打扰用户的新进展或待办，**只回复 `HEARTBEAT_OK`**，不要附带任何多余文字。
"""


class BotConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bot_name: str = Field(default="小穗", min_length=1, max_length=40)
    proactive_enabled: bool = True
    heartbeat_enabled: bool = False
    heartbeat_interval_minutes: int = Field(default=30, ge=5, le=1440)
    quiet_hours_start: str | None = Field(default="23:00", pattern=r"^\d{2}:\d{2}$")
    quiet_hours_end: str | None = Field(default="08:00", pattern=r"^\d{2}:\d{2}$")
    close_to_tray: bool = True
    notify_desktop_tasks: Literal["exceptions_only", "all"] = "exceptions_only"
    wechat_push_enabled: bool = True


class BotConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bot_name: str | None = Field(default=None, min_length=1, max_length=40)
    proactive_enabled: bool | None = None
    heartbeat_enabled: bool | None = None
    heartbeat_interval_minutes: int | None = Field(default=None, ge=5, le=1440)
    quiet_hours_start: str | None = Field(default=None, pattern=r"^(\d{2}:\d{2})?$")
    quiet_hours_end: str | None = Field(default=None, pattern=r"^(\d{2}:\d{2})?$")
    close_to_tray: bool | None = None
    notify_desktop_tasks: Literal["exceptions_only", "all"] | None = None
    wechat_push_enabled: bool | None = None


class BotSoulView(BaseModel):
    config: BotConfig
    soul: str
    heartbeat: str
    soul_path: str
    heartbeat_path: str
    soul_updated_at: str
    heartbeat_updated_at: str


class BotSoulUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    soul: str | None = Field(default=None, max_length=MAX_SOUL_CHARS)
    heartbeat: str | None = Field(default=None, max_length=MAX_HEARTBEAT_CHARS)
    config: BotConfigUpdate | None = None


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class BotSoulStore:
    """File-backed store for ``SOUL.md``, ``HEARTBEAT.md`` and ``bot_config.json``."""

    def __init__(self, settings_directory: Path):
        self.root = settings_directory / "bot"
        self.soul_path = self.root / "SOUL.md"
        self.heartbeat_path = self.root / "HEARTBEAT.md"
        self.config_path = self.root / "bot_config.json"
        self.history_dir = self.root / "revisions"
        self.lock = threading.RLock()
        self.ensure()

    def ensure(self) -> None:
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            if not self.soul_path.is_file():
                _atomic_write_text(self.soul_path, DEFAULT_SOUL_MD.strip() + "\n")
            if not self.heartbeat_path.is_file():
                _atomic_write_text(self.heartbeat_path, DEFAULT_HEARTBEAT_MD.strip() + "\n")
            if not self.config_path.is_file():
                _atomic_write_text(
                    self.config_path,
                    json.dumps(BotConfig().model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
                )

    def read_config(self) -> BotConfig:
        self.ensure()
        with self.lock:
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                return BotConfig.model_validate(raw if isinstance(raw, dict) else {})
            except Exception:
                return BotConfig()

    def read_soul_text(self) -> str:
        self.ensure()
        with self.lock:
            try:
                return self.soul_path.read_text(encoding="utf-8")
            except OSError:
                return DEFAULT_SOUL_MD

    def read_heartbeat_text(self) -> str:
        self.ensure()
        with self.lock:
            try:
                return self.heartbeat_path.read_text(encoding="utf-8")
            except OSError:
                return DEFAULT_HEARTBEAT_MD

    @staticmethod
    def _mtime_iso(path: Path) -> str:
        try:
            from datetime import datetime, timezone

            return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
        except OSError:
            return now()

    def view(self) -> BotSoulView:
        self.ensure()
        with self.lock:
            return BotSoulView(
                config=self.read_config(),
                soul=self.read_soul_text(),
                heartbeat=self.read_heartbeat_text(),
                soul_path=str(self.soul_path),
                heartbeat_path=str(self.heartbeat_path),
                soul_updated_at=self._mtime_iso(self.soul_path),
                heartbeat_updated_at=self._mtime_iso(self.heartbeat_path),
            )

    def _archive_previous(self, target: Path, actor: str, reason: str) -> None:
        if not target.is_file():
            return
        try:
            self.history_dir.mkdir(parents=True, exist_ok=True)
            stamp = now().replace(":", "").replace(".", "")
            backup = self.history_dir / f"{target.stem}-{stamp}-{actor}.md"
            header = f"<!-- archived_at={now()} actor={actor} reason={reason[:120]} -->\n"
            _atomic_write_text(backup, header + target.read_text(encoding="utf-8"))
            backups = sorted(self.history_dir.glob(f"{target.stem}-*.md"))
            for old in backups[:-30]:
                old.unlink(missing_ok=True)
        except OSError:
            pass

    def update(self, body: BotSoulUpdate, *, actor: str = "user", reason: str = "") -> BotSoulView:
        self.ensure()
        with self.lock:
            if body.soul is not None:
                cleaned = body.soul.strip()
                if not cleaned:
                    raise UserError("SOUL.md 内容不能为空", "bot_soul_empty", 422)
                if cleaned + "\n" != self.read_soul_text():
                    self._archive_previous(self.soul_path, actor, reason)
                    _atomic_write_text(self.soul_path, cleaned + "\n")
            if body.heartbeat is not None:
                cleaned_hb = body.heartbeat.strip()
                if not cleaned_hb:
                    raise UserError("HEARTBEAT.md 内容不能为空", "bot_heartbeat_empty", 422)
                if cleaned_hb + "\n" != self.read_heartbeat_text():
                    self._archive_previous(self.heartbeat_path, actor, reason)
                    _atomic_write_text(self.heartbeat_path, cleaned_hb + "\n")
            if body.config is not None:
                current = self.read_config().model_dump()
                patch = body.config.model_dump(exclude_none=True)
                for key in ("quiet_hours_start", "quiet_hours_end"):
                    if patch.get(key) == "":
                        patch[key] = None
                merged = BotConfig.model_validate(current | patch)
                _atomic_write_text(
                    self.config_path,
                    json.dumps(merged.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
                )
            return self.view()

    def reset_defaults(self, target: Literal["soul", "heartbeat", "both"] = "both") -> BotSoulView:
        return self.update(
            BotSoulUpdate(
                soul=DEFAULT_SOUL_MD if target in ("soul", "both") else None,
                heartbeat=DEFAULT_HEARTBEAT_MD if target in ("heartbeat", "both") else None,
            ),
            actor="user",
            reason="reset_defaults",
        )


def bot_soul_tools(store: BotSoulStore, *, read_only: bool = False) -> FunctionToolset:
    tools = FunctionToolset(max_retries=2)

    @tools.tool
    def read_bot_soul(ctx: RunContext) -> dict:
        """Read your current SOUL.md persona, HEARTBEAT.md patrol checklist, and Bot settings."""
        ctx.deps.check_binding()
        view = store.view()
        return {
            "bot_name": view.config.bot_name,
            "soul": view.soul,
            "heartbeat": view.heartbeat,
            "heartbeat_enabled": view.config.heartbeat_enabled,
            "heartbeat_interval_minutes": view.config.heartbeat_interval_minutes,
            "quiet_hours": [view.config.quiet_hours_start, view.config.quiet_hours_end],
        }

    if read_only:
        return tools

    @tools.tool
    def update_bot_soul(
        ctx: RunContext,
        soul: str | None = None,
        heartbeat: str | None = None,
        bot_name: str | None = None,
        heartbeat_enabled: bool | None = None,
        heartbeat_interval_minutes: int | None = None,
        reason: str = "",
    ) -> dict:
        """Update your SOUL.md persona, HEARTBEAT.md patrol checklist, or Bot name/heartbeat cadence.

        Only call this when the user asks to customize your name, personality, communication style,
        behavioral rules, or periodic patrol checklist. Preserve existing rules that were not changed.
        """
        ctx.deps.check_binding()
        if soul is None and heartbeat is None and bot_name is None and heartbeat_enabled is None and heartbeat_interval_minutes is None:
            raise ModelRetry("Provide at least one field (soul, heartbeat, bot_name, heartbeat_enabled, or heartbeat_interval_minutes) to update.")
        cfg = None
        if any(item is not None for item in (bot_name, heartbeat_enabled, heartbeat_interval_minutes)):
            cfg = BotConfigUpdate(
                bot_name=bot_name,
                heartbeat_enabled=heartbeat_enabled,
                heartbeat_interval_minutes=heartbeat_interval_minutes,
            )
        try:
            updated = store.update(
                BotSoulUpdate(soul=soul, heartbeat=heartbeat, config=cfg),
                actor="bot",
                reason=reason or "user_instructed_update",
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        return {
            "bot_name": updated.config.bot_name,
            "soul_updated_at": updated.soul_updated_at,
            "heartbeat_updated_at": updated.heartbeat_updated_at,
            "heartbeat_enabled": updated.config.heartbeat_enabled,
            "heartbeat_interval_minutes": updated.config.heartbeat_interval_minutes,
        }

    return tools
