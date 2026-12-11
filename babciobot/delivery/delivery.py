"""Deliver one training material to the shared group, with the Work button (Заряджай).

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

from babciobot.config import UNSET_CHAT_ID, Config, ConfigError, get_bot_token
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
    SeriesResult,
    SpoilerPart,
)
from babciobot.delivery.render import render_spoiler
from babciobot.delivery.telegram import TelegramSender

LOG = logging.getLogger(__name__)

PARSE_MODE = "HTML"
WORK_BUTTON_TEXT = "Заряджай"
_START_PREFIX = "m"


class Delivery:
    """Send text, a photo or spoiler text to the group and record the message id."""

    def __init__(
        self,
        *,
        config: Config,
        sender: Sender,
        store: PostedMaterialStore,
        group_chat_id: int,
        runtime_config: GroupChatIdStore | None = None,
        now_iso: Callable[[], str] = utc_now_iso,
        dry_run: bool = False,
    ) -> None:
        """Bind the group chat id, the Work button bot name, and the injected seams.

        Args:
            config: Loaded config; its ``bot_username`` names the Work button deep link.
            sender: The Telegram send seam; tests pass a fake.
            store: Where ``mark_posted`` records the Telegram message id.
            group_chat_id: Chat id of the ``[groups.<slug>]`` this run serves (LAG-1201).
            runtime_config: Optional ``config``-table writer for a post-migration group id.
            now_iso: Clock seam returning an ISO8601 UTC timestamp.
            dry_run: Render and return the message but call neither sender nor store.

        Raises:
            ConfigError: if ``group_chat_id`` is still the unset sentinel, or the bot
                username is empty.
        """
        if group_chat_id == UNSET_CHAT_ID:
            raise ConfigError(
                f"Group chat id is not configured yet (still {UNSET_CHAT_ID}). Fix: set "
                f"chat_id under [groups.<slug>] in config.toml (or [chats] group), then "
                f"rerun. Group ids are negative."
            )
        self._group_chat_id = group_chat_id
        self._bot_username = config.telegram.bot_username.strip()
        if not self._bot_username:
            raise ConfigError(
                "telegram.bot_username is empty; the Work button needs the bot's @name."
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
        group_chat_id: int,
        runtime_config: GroupChatIdStore | None = None,
        dry_run: bool = False,
    ) -> Delivery:
        """Build a Delivery that sends through a one-shot Bot with the configured token."""
        return cls(
            config=config,
            sender=TelegramSender(get_bot_token(config)),
            store=store,
            group_chat_id=group_chat_id,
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

    def post_spoiler_series(
        self, material_id: int, parts: Sequence[SpoilerPart]
    ) -> SeriesResult:
        """Post one message per part, each opening only its own spoiler; button on the last.

        Telegram opens every spoiler in one message on a single tap, so a material with
        several answers is sent as one message per answer (LAG-1214). The first message id
        is recorded on the material as soon as Telegram accepts it, so a later failure
        leaves the material posted and a retry never duplicates it.

        Raises:
            ValueError: if ``parts`` is empty or a hidden fragment is absent from its text.
            DeliveryError: if a send fails (naming what was already sent) or the message
                ids cannot be stored after the series was sent.
        """
        rendered = tuple(render_spoiler(part.text, part.hidden) for part in parts)
        if not rendered:
            raise ValueError("post_spoiler_series needs at least one part.")
        result = SeriesResult(
            kind="spoiler_series",
            material_id=material_id,
            chat_id=self._group_chat_id,
            message_ids=(),
            texts=rendered,
            parse_mode=PARSE_MODE,
            button_url=self._discuss_url(material_id),
            dry_run=self._dry_run,
        )
        if self._dry_run:
            LOG.info(
                "dry-run: would post spoiler_series material_id=%s as %d messages to chat %s",
                material_id,
                len(rendered),
                self._group_chat_id,
            )
            return result

        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton(WORK_BUTTON_TEXT, url=result.button_url)]]
        )
        sent_ids: list[int] = []
        for position, text in enumerate(rendered, start=1):
            try:
                sent = self._sender.send_message(
                    self._group_chat_id,
                    text,
                    parse_mode=PARSE_MODE,
                    reply_markup=markup if position == len(rendered) else None,
                )
            except GroupMigrated as exc:
                handle_group_migration(
                    exc,
                    group_chat_id=self._group_chat_id,
                    runtime_config=self._runtime_config,
                )
            except Exception as exc:  # noqa: BLE001 - translate the transport into our failure
                LOG.error(
                    "spoiler_series failed at part %s/%s: material_id=%s chat=%s: %s: %s",
                    position,
                    len(rendered),
                    material_id,
                    self._group_chat_id,
                    type(exc).__name__,
                    exc,
                )
                sent_note = ", ".join(f"message_id={mid}" for mid in sent_ids) or "none"
                follow_up = (
                    "The material is marked posted and will not be re-sent."
                    if sent_ids
                    else "Nothing was sent; the material is still 'created'."
                )
                raise DeliveryError(
                    f"posted {len(sent_ids)} of {len(rendered)} messages for "
                    f"material_id={material_id} to group {self._group_chat_id} "
                    f"({sent_note}) then part {position} failed: {type(exc).__name__}: {exc}. "
                    f"{follow_up}"
                ) from exc
            sent_ids.append(sent.message_id)
            if position == 1:
                self._record("spoiler_series", material_id, sent.message_id)

        message_ids = tuple(sent_ids)
        self._store_message_ids(material_id, message_ids)
        return replace(result, message_ids=message_ids)

    def post_plain_text(self, text: str) -> PlainResult:
        """Post a mode report to the group: escaped text, no Work button, no store write."""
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
        self._record(result.kind, result.material_id, message_id)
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
            [[InlineKeyboardButton(WORK_BUTTON_TEXT, url=result.button_url)]]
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

    def _record(self, kind: str, material_id: int, message_id: int) -> None:
        """Store the first message id on the material, or raise a clear failure."""
        try:
            stored = self._store.mark_posted(
                material_id, group_message_id=message_id, now_iso=self._now_iso()
            )
        except Exception as exc:  # noqa: BLE001 - the send succeeded; report the store failure
            LOG.error(
                "posted %s material_id=%s message_id=%s but storing the id failed: %s: %s",
                kind,
                material_id,
                message_id,
                type(exc).__name__,
                exc,
            )
            raise DeliveryError(
                f"posted {kind} material_id={material_id} to group "
                f"{self._group_chat_id} but storing message_id={message_id} failed: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        if not stored:
            raise DeliveryError(
                f"posted {kind} material_id={material_id} to group "
                f"{self._group_chat_id}, but the material was not in 'created' status, so "
                f"message_id={message_id} was not stored"
            )
        LOG.info(
            "posted %s material_id=%s message_id=%s to chat %s",
            kind,
            material_id,
            message_id,
            self._group_chat_id,
        )

    def _store_message_ids(
        self, material_id: int, message_ids: Sequence[int]
    ) -> None:
        """Store the full message-id list of a series, or raise a clear failure."""
        try:
            self._store.set_message_ids(material_id, message_ids=message_ids)
        except Exception as exc:  # noqa: BLE001 - the series is out; report the store failure
            LOG.error(
                "posted spoiler_series material_id=%s as %s but storing the ids failed: %s: %s",
                material_id,
                list(message_ids),
                type(exc).__name__,
                exc,
            )
            raise DeliveryError(
                f"posted spoiler_series material_id={material_id} to group "
                f"{self._group_chat_id} as {len(message_ids)} messages but storing the ids "
                f"{list(message_ids)} failed: {type(exc).__name__}: {exc}"
            ) from exc
        LOG.info(
            "posted spoiler_series material_id=%s message_ids=%s to chat %s",
            material_id,
            list(message_ids),
            self._group_chat_id,
        )
