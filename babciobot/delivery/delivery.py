"""Deliver one training material to the shared group, with a Discuss button.

Every kind — plain text, a photo with caption, text with hidden ``<tg-spoiler>`` parts —
goes through :meth:`Delivery._deliver`, so all three carry the same inline button and all
three record the Telegram message id on the material. The class is a one-shot sender: it
takes a :class:`~babciobot.delivery.models.Sender` seam (fake in tests), never builds an
``Application``, and raises :class:`DeliveryError` for the runner to turn into exit 1.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from babciobot.config import Config, ConfigError, get_bot_token
from babciobot.db.schema import utc_now_iso
from babciobot.delivery.migration import handle_group_migration
from babciobot.delivery.models import (
    DeliveryError,
    DeliveryResult,
    GroupChatIdStore,
    GroupMigrated,
    PlainResult,
    PostedMaterialStore,
    Sender,
)
from babciobot.delivery.render import render_spoiler
from babciobot.delivery.telegram import TelegramSender

LOG = logging.getLogger(__name__)

PARSE_MODE = "HTML"
DISCUSS_TEXT = "💬 Discuss"
_START_PREFIX = "m"


class Delivery:
    """Send text, a photo or spoiler text to the group and record the message id."""

    def __init__(
        self,
        *,
        config: Config,
        sender: Sender,
        store: PostedMaterialStore,
        runtime_config: GroupChatIdStore | None = None,
        now_iso: Callable[[], str] = utc_now_iso,
        dry_run: bool = False,
    ) -> None:
        """Bind the group id, the Discuss bot name, and the injected seams.

        Args:
            config: Loaded config; its ``[chats] group`` and ``bot_username`` are used.
            sender: The Telegram send seam; tests pass a fake.
            store: Where ``mark_posted`` records the Telegram message id.
            runtime_config: Optional ``config``-table writer for a post-migration group id.
            now_iso: Clock seam returning an ISO8601 UTC timestamp.
            dry_run: Render and return the message but call neither sender nor store.
        """
        self._group_chat_id = config.chats.require("group")
        self._bot_username = config.telegram.bot_username.strip()
        if not self._bot_username:
            raise ConfigError(
                "telegram.bot_username is empty; the Discuss button needs the bot's @name."
            )
        self._sender = sender
        self._store = store
        self._runtime_config = runtime_config
        self._now_iso = now_iso
        self._dry_run = dry_run

    @classmethod
    def from_config(
        cls,
        config: Config,
        store: PostedMaterialStore,
        *,
        runtime_config: GroupChatIdStore | None = None,
        dry_run: bool = False,
    ) -> Delivery:
        """Build a Delivery that sends through a one-shot Bot with the configured token."""
        return cls(
            config=config,
            sender=TelegramSender(get_bot_token(config)),
            store=store,
            runtime_config=runtime_config,
            dry_run=dry_run,
        )

    def post_text(self, material_id: int, text: str) -> DeliveryResult:
        """Post plain text, HTML-escaped, to the group."""
        return self._deliver("text", material_id, text=html.escape(text, quote=False))

    def post_photo(
        self, material_id: int, photo: Path | bytes, caption: str
    ) -> DeliveryResult:
        """Post a photo (a file path or raw bytes) with an HTML-escaped caption.

        Raises:
            DeliveryError: if a file path points at a missing file.
        """
        if isinstance(photo, Path) and not photo.is_file():
            raise DeliveryError(f"photo file not found: {photo}")
        return self._deliver(
            "photo", material_id, text=html.escape(caption, quote=False), photo=photo
        )

    def post_spoiler(
        self, material_id: int, text: str, *, hidden: Sequence[str]
    ) -> DeliveryResult:
        """Post text whose hidden fragments are Telegram spoilers until tapped.

        Raises:
            ValueError: if a hidden fragment is empty or does not occur in ``text``.
        """
        return self._deliver("spoiler", material_id, text=render_spoiler(text, hidden))

    def post_plain_text(self, text: str) -> PlainResult:
        """Post a mode report to the group: escaped text, no Discuss button, no store write."""
        escaped = html.escape(text, quote=False)
        result = PlainResult(
            chat_id=self._group_chat_id,
            message_id=None,
            text=escaped,
            parse_mode=PARSE_MODE,
            dry_run=self._dry_run,
        )
        if self._dry_run:
            LOG.info(
                "dry-run: would post report to chat %s: %s", self._group_chat_id, escaped
            )
            return result
        return replace(result, message_id=self._send_plain(escaped))

    def _discuss_url(self, material_id: int) -> str:
        """Return the deep link that opens coaching talk for one material."""
        return f"https://t.me/{self._bot_username}?start={_START_PREFIX}{material_id}"

    def _deliver(
        self,
        kind: str,
        material_id: int,
        *,
        text: str,
        photo: Path | bytes | None = None,
    ) -> DeliveryResult:
        """Preview, send (unless dry-run), and record the message id."""
        result = self._preview(kind, material_id, text=text, photo=photo)
        if self._dry_run:
            LOG.info(
                "dry-run: would post %s material_id=%s to chat %s: %s",
                kind,
                material_id,
                self._group_chat_id,
                text,
            )
            return result
        message_id = self._send(result)
        self._record(result, message_id)
        return replace(result, message_id=message_id)

    def _preview(
        self,
        kind: str,
        material_id: int,
        *,
        text: str,
        photo: Path | bytes | None = None,
    ) -> DeliveryResult:
        """Build the result a send would produce, message id not yet known."""
        return DeliveryResult(
            kind=kind,
            material_id=material_id,
            chat_id=self._group_chat_id,
            message_id=None,
            text=text,
            parse_mode=PARSE_MODE,
            button_url=self._discuss_url(material_id),
            photo=photo,
            dry_run=self._dry_run,
        )

    def _send(self, result: DeliveryResult) -> int:
        """Send one prepared material message and return its Telegram message id."""
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton(DISCUSS_TEXT, url=result.button_url)]]
        )
        try:
            if result.photo is not None:
                sent = self._sender.send_photo(
                    self._group_chat_id,
                    result.photo,
                    caption=result.text,
                    parse_mode=PARSE_MODE,
                    reply_markup=markup,
                )
            else:
                sent = self._sender.send_message(
                    self._group_chat_id,
                    result.text,
                    parse_mode=PARSE_MODE,
                    reply_markup=markup,
                )
        except GroupMigrated as exc:
            handle_group_migration(
                exc,
                group_chat_id=self._group_chat_id,
                runtime_config=self._runtime_config,
            )
        except Exception as exc:  # noqa: BLE001 - translate the transport into our failure
            LOG.error(
                "delivery failed: %s material_id=%s chat=%s: %s: %s",
                result.kind,
                result.material_id,
                self._group_chat_id,
                type(exc).__name__,
                exc,
            )
            raise DeliveryError(
                f"failed to post {result.kind} for material_id={result.material_id} to group "
                f"{self._group_chat_id}: {type(exc).__name__}: {exc}"
            ) from exc
        return sent.message_id

    def _send_plain(self, text: str) -> int:
        """Send one report message with no keyboard and return its Telegram message id."""
        try:
            sent = self._sender.send_message(
                self._group_chat_id, text, parse_mode=PARSE_MODE, reply_markup=None
            )
        except GroupMigrated as exc:
            handle_group_migration(
                exc,
                group_chat_id=self._group_chat_id,
                runtime_config=self._runtime_config,
            )
        except Exception as exc:  # noqa: BLE001 - translate the transport into our failure
            LOG.error(
                "report delivery failed: chat=%s: %s: %s",
                self._group_chat_id,
                type(exc).__name__,
                exc,
            )
            raise DeliveryError(
                f"failed to post report to group {self._group_chat_id}: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        return sent.message_id

    def _record(self, result: DeliveryResult, message_id: int) -> None:
        """Store the message id on the material, or raise a clear failure."""
        try:
            stored = self._store.mark_posted(
                result.material_id, group_message_id=message_id, now_iso=self._now_iso()
            )
        except Exception as exc:  # noqa: BLE001 - the send succeeded; report the store failure
            LOG.error(
                "posted %s material_id=%s message_id=%s but storing the id failed: %s: %s",
                result.kind,
                result.material_id,
                message_id,
                type(exc).__name__,
                exc,
            )
            raise DeliveryError(
                f"posted {result.kind} material_id={result.material_id} to group "
                f"{self._group_chat_id} but storing message_id={message_id} failed: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        if not stored:
            raise DeliveryError(
                f"posted {result.kind} material_id={result.material_id} to group "
                f"{self._group_chat_id}, but the material was not in 'created' status, so "
                f"message_id={message_id} was not stored"
            )
        LOG.info(
            "posted %s material_id=%s message_id=%s to chat %s",
            result.kind,
            result.material_id,
            message_id,
            self._group_chat_id,
        )
