"""Messaging channel gateway and adapters for the Personal Bot."""

from .base import (
    ChannelAdapter,
    ChannelGateway,
    ChannelHealthView,
    InboundChannelBatch,
    InboundChannelItem,
)
from .wechat_ilink import WeChatILinkChannel, WeChatILinkStatus

__all__ = [
    "ChannelAdapter",
    "ChannelGateway",
    "ChannelHealthView",
    "InboundChannelBatch",
    "InboundChannelItem",
    "WeChatILinkChannel",
    "WeChatILinkStatus",
]
