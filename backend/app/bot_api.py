"""FastAPI endpoints for the Personal Bot (`/api/v1/bot`)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from .agent.bot_projects import BotDelegationView
from .agent.bot_scheduler import (
    BotHeartbeatState,
    BotNotificationView,
    BotScheduleCreate,
    BotScheduleUpdate,
    BotScheduleView,
)
from .agent.bot_service import BotOverview, BotService
from .agent.bot_soul import BotSoulUpdate, BotSoulView
from .agent.channels.base import ChannelHealthView
from .agent.channels.wechat_ilink import (
    WeChatILinkConfigUpdate,
    WeChatILinkStatus,
    WeChatQrStartView,
    WeChatQrStatusView,
)
from .core import UserError


class SenderActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sender_id: str = Field(min_length=1, max_length=200)


class NotificationReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notification_ids: list[str] | None = Field(default=None, max_length=200)


class SoulResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Literal["soul", "heartbeat", "both"] = "both"


class ProactiveTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(
        default="👋 这是来自表型解析个人助理的微信渠道连接测试消息。",
        min_length=1,
        max_length=2000,
    )


class ProactiveTestResult(BaseModel):
    delivered: bool


def bot_router(bot: BotService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/bot", tags=["bot"])

    @router.get("/overview", response_model=BotOverview)
    def get_overview() -> BotOverview:
        return bot.overview()

    @router.get("/soul", response_model=BotSoulView)
    def get_soul() -> BotSoulView:
        return bot.soul.view()

    @router.put("/soul", response_model=BotSoulView)
    def update_soul(body: BotSoulUpdate) -> BotSoulView:
        result = bot.soul.update(body, actor="user", reason="settings_edit")
        bot._emit_bot_updated()
        return result

    @router.post("/soul:reset", response_model=BotSoulView)
    def reset_soul(body: SoulResetRequest) -> BotSoulView:
        result = bot.soul.reset_defaults(body.target)
        bot._emit_bot_updated()
        return result

    @router.post("/heartbeat:run", response_model=BotHeartbeatState)
    async def run_heartbeat_now() -> BotHeartbeatState:
        return await bot.scheduler.trigger_heartbeat_now()

    @router.get("/schedules", response_model=list[BotScheduleView])
    def list_schedules(include_disabled: bool = True) -> list[BotScheduleView]:
        return bot.scheduler.list_schedules(include_disabled=include_disabled)

    @router.post("/schedules", response_model=BotScheduleView, status_code=201)
    def create_schedule(body: BotScheduleCreate) -> BotScheduleView:
        return bot.scheduler.create_schedule(body, created_by="user")

    @router.patch("/schedules/{schedule_id}", response_model=BotScheduleView)
    def update_schedule(schedule_id: str, body: BotScheduleUpdate) -> BotScheduleView:
        return bot.scheduler.update_schedule(schedule_id, body)

    @router.delete("/schedules/{schedule_id}")
    def delete_schedule(schedule_id: str) -> dict:
        return bot.scheduler.delete_schedule(schedule_id)

    @router.post("/schedules/{schedule_id}:run", response_model=BotScheduleView)
    async def trigger_schedule_now(schedule_id: str) -> BotScheduleView:
        return await bot.scheduler.trigger_now(schedule_id)

    @router.get("/delegations", response_model=list[BotDelegationView])
    def list_delegations(status: str = "all", limit: int = 30) -> list[BotDelegationView]:
        return bot.delegations.list_delegations(status=status, limit=limit)

    @router.post("/delegations/{delegation_id}:cancel", response_model=BotDelegationView)
    async def cancel_delegation(delegation_id: str) -> BotDelegationView:
        result = bot.delegations.cancel_delegation(delegation_id)
        bot._emit_bot_updated()
        return result

    @router.get("/notifications", response_model=list[BotNotificationView])
    def list_notifications(unread_only: bool = False, limit: int = 50) -> list[BotNotificationView]:
        return bot.state_db.list_notifications(unread_only=unread_only, limit=limit)

    @router.post("/notifications:read")
    def mark_notifications_read(body: NotificationReadRequest) -> dict:
        updated = bot.state_db.mark_notifications_read(body.notification_ids)
        bot._emit_bot_updated()
        return {"marked": updated, "unread_count": bot.state_db.unread_count()}

    # --- WeChat iLink Channel Management --------------------------------------

    @router.get("/channels/wechat", response_model=WeChatILinkStatus)
    def get_wechat_status() -> WeChatILinkStatus:
        return bot.wechat.status()

    @router.patch("/channels/wechat", response_model=WeChatILinkStatus)
    def update_wechat_config(body: WeChatILinkConfigUpdate) -> WeChatILinkStatus:
        return bot.wechat.update_config(body)

    @router.post("/channels/wechat/qr", response_model=WeChatQrStartView)
    async def start_wechat_qr() -> WeChatQrStartView:
        return await bot.wechat.start_qr_login()

    @router.get("/channels/wechat/qr/{qrcode}", response_model=WeChatQrStatusView)
    async def poll_wechat_qr(qrcode: str) -> WeChatQrStatusView:
        return await bot.wechat.check_qr_status(qrcode)

    @router.post("/channels/wechat/bind", response_model=WeChatILinkStatus)
    def open_wechat_bind_window(seconds: int = 600) -> WeChatILinkStatus:
        return bot.wechat.open_bind_window(seconds=seconds)

    @router.post("/channels/wechat/logout", response_model=WeChatILinkStatus)
    def logout_wechat() -> WeChatILinkStatus:
        return bot.wechat.logout()

    @router.post("/channels/wechat/senders:approve", response_model=WeChatILinkStatus)
    def approve_wechat_sender(body: SenderActionRequest) -> WeChatILinkStatus:
        return bot.wechat.approve_unknown_sender(body.sender_id)

    @router.post("/channels/wechat/owners:remove", response_model=WeChatILinkStatus)
    def remove_wechat_owner(body: SenderActionRequest) -> WeChatILinkStatus:
        return bot.wechat.remove_owner(body.sender_id)

    @router.get("/channels/wechat/health", response_model=ChannelHealthView)
    def check_wechat_health(offline: bool = False) -> ChannelHealthView:
        return bot.wechat.health(offline=offline)

    @router.post("/channels/wechat:test", response_model=ProactiveTestResult)
    async def send_wechat_test(body: ProactiveTestRequest) -> ProactiveTestResult:
        st = bot.wechat.status()
        if not st.authenticated:
            raise UserError("尚未扫码登录微信 iLink", "wechat_not_logged_in", 409)
        if not st.owner_id:
            raise UserError("尚未绑定 Owner 微信号，请先开启绑定窗口并在微信发送首条消息", "wechat_no_owner", 409)
        delivered = await bot.wechat.send_proactive_text(body.text)
        if not delivered:
            raise UserError("测试消息发送失败，请先在微信给机器人发一条消息刷新会话令牌后重试", "wechat_send_failed", 502)
        return ProactiveTestResult(delivered=True)

    return router
