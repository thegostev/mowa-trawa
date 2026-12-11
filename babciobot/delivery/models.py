"""The delivery seam: protocols, the frozen result, and the two exceptions.

``delivery`` sits beside ``materials`` in the layer table and may import ``core`` only.
That is why the material repository arrives here as :class:`PostedMaterialStore` and the
runtime-config write as :class:`GroupChatIdStore`: the caller (``cli/``) injects the real
objects, so this package never imports a sibling layer.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from telegram import InlineKeyboardMarkup


class DeliveryError(Exception):
    """A material could not be delivered or its message id could not be recorded."""


class GroupMigrated(DeliveryError):
    """Telegram moved the group to a supergroup, so its chat id changed."""

    def __init__(self, new_chat_id: int, message: str | None = None) -> None:
        """Store the new chat id alongside the human-readable failure message."""
        self.new_chat_id = new_chat_id
        super().__init__(message or f"Telegram group migrated to chat id {new_chat_id}.")


class SentMessage(Protocol):
    """The one attribute delivery needs from a sent Telegram message."""

    message_id: int


class Sender(Protocol):
    """The Telegram send seam; the real implementation is :class:`TelegramSender`."""

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        parse_mode: str,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> SentMessage:
        """Send an HTML text message (optionally with a keyboard) and return it."""

    def send_photo(
        self,
        chat_id: int,
        photo: Path | bytes,
        *,
        caption: str,
        parse_mode: str,
        reply_markup: InlineKeyboardMarkup,
    ) -> SentMessage:
        """Send a photo with an HTML caption and return the sent message."""


@runtime_checkable
class PostedMaterialStore(Protocol):
    """Where delivery records the Telegram message ids of a material.

    Matches :meth:`babciobot.materials.MaterialsRepository.mark_posted` (and
    ``set_message_ids``); the caller passes that repository in because ``delivery`` may
    not import the ``materials`` layer.
    """

    def mark_posted(self, material_id: int, *, group_message_id: int, now_iso: str) -> bool:
        """Move the material to ``posted``; return False when it was not in ``created``."""

    def set_message_ids(self, material_id: int, *, message_ids: Sequence[int]) -> None:
        """Store every message id of a multi-message material (the first is already stored)."""


class GroupChatIdStore(Protocol):
    """Where delivery records a post-migration group chat id (the runtime ``config`` table)."""

    def set_group_chat_id(self, chat_id: int) -> None:
        """Persist the new group chat id for later runs."""


@dataclass(frozen=True)
class SpoilerPart:
    """One message of a spoiler series: the text plus the fragments it hides.

    Telegram opens every spoiler in a message on one tap, so a multi-answer material is
    posted as one message per answer (LAG-1214).
    """

    text: str
    hidden: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeliveryResult:
    """What delivery rendered, and the Telegram message id when it actually sent.

    ``message_id`` is ``None`` on a dry run, when the sender was never called. ``text`` is
    the rendered HTML body (or the photo caption).
    """

    kind: str  # "text", "photo" or "spoiler"
    material_id: int
    chat_id: int
    message_id: int | None
    text: str
    parse_mode: str
    button_url: str
    photo: Path | bytes | None = None
    dry_run: bool = False


@dataclass(frozen=True)
class SeriesResult:
    """A material posted as one message per part, with every Telegram message id.

    ``message_ids`` is ``()`` on a dry run; ``texts`` holds the rendered HTML body of each
    message. The Work button rides on the last message only.
    """

    kind: str  # "spoiler_series"
    material_id: int
    chat_id: int
    message_ids: tuple[int, ...]
    texts: tuple[str, ...]
    parse_mode: str
    button_url: str
    dry_run: bool = False


@dataclass(frozen=True)
class PlainResult:
    """A mode report posted without a Discuss button (heartbeat and failure notices)."""

    chat_id: int
    message_id: int | None
    text: str
    parse_mode: str
    dry_run: bool = False
