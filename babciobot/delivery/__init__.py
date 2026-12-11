"""Delivery: send one training material to the shared group, with a Discuss button.

The public entry point is :class:`Delivery`: three calls (text, photo, spoiler), one
inline button, one stored Telegram message id. The material repository and the runtime
config writer are injected as protocols because this layer may import ``core`` only.
"""

from __future__ import annotations

from babciobot.delivery.delivery import Delivery
from babciobot.delivery.models import (
    DeliveryError,
    DeliveryResult,
    GroupChatIdStore,
    GroupMigrated,
    PostedMaterialStore,
    Sender,
    SentMessage,
    SeriesResult,
    SpoilerPart,
)
from babciobot.delivery.render import render_spoiler
from babciobot.delivery.stores import SqliteGroupChatIdStore
from babciobot.delivery.telegram import TelegramSender, translate_telegram_error

__all__ = [
    "Delivery",
    "DeliveryError",
    "DeliveryResult",
    "GroupChatIdStore",
    "GroupMigrated",
    "PostedMaterialStore",
    "Sender",
    "SentMessage",
    "SeriesResult",
    "SpoilerPart",
    "SqliteGroupChatIdStore",
    "TelegramSender",
    "render_spoiler",
    "translate_telegram_error",
]
