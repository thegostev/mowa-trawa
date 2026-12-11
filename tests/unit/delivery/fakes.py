"""Fakes for the delivery tests: no socket, no real material store, no clock."""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from babciobot.config import ChatsConfig

GROUP = -1001234567890


@dataclass(frozen=True)
class FakeSent:
    """The one attribute Delivery reads off a Telegram message."""

    message_id: int


class FakeSender:
    """Records send calls; optionally raises a prepared exception."""

    def __init__(
        self,
        *,
        fail_with: BaseException | None = None,
        fail_on_call: int | None = None,
    ) -> None:
        """Args:
        fail_with: Exception raised instead of sending, by default on every send.
        fail_on_call: Raise ``fail_with`` only on this 1-based send, then keep sending.
        """
        self.calls: list[dict[str, Any]] = []
        self._fail_with = fail_with
        self._fail_on_call = fail_on_call
        self._text_ids = 101

    def _maybe_fail(self) -> None:
        """Raise the prepared exception when this send is the one configured to fail."""
        if self._fail_with is None:
            return
        call_number = len(self.calls) + 1
        if self._fail_on_call is None or call_number == self._fail_on_call:
            raise self._fail_with

    def send_message(
        self, chat_id: int, text: str, *, parse_mode: str, reply_markup: Any
    ) -> FakeSent:
        """Record a text send and return the next message id (101, 102, ...)."""
        self._maybe_fail()
        message_id = self._text_ids
        self._text_ids += 1
        self.calls.append(
            {
                "kind": "text",
                "chat_id": chat_id,
                "text": text,
                "message_id": message_id,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            }
        )
        return FakeSent(message_id=message_id)

    def send_photo(
        self,
        chat_id: int,
        photo: Path | bytes,
        *,
        caption: str,
        parse_mode: str,
        reply_markup: Any,
    ) -> FakeSent:
        """Record a photo send and return a fixed message id."""
        self._maybe_fail()
        self.calls.append(
            {
                "kind": "photo",
                "chat_id": chat_id,
                "photo": photo,
                "caption": caption,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            }
        )
        return FakeSent(message_id=202)


@dataclass
class FakeStore:
    """A material store that records mark_posted and set_message_ids calls."""

    marks: list[dict[str, Any]] = field(default_factory=list)
    message_ids: list[tuple[int, tuple[int, ...]]] = field(default_factory=list)
    result: bool = True

    def mark_posted(self, material_id: int, *, group_message_id: int, now_iso: str) -> bool:
        """Record the id and return the configured result."""
        self.marks.append(
            {
                "material_id": material_id,
                "group_message_id": group_message_id,
                "now_iso": now_iso,
            }
        )
        return self.result

    def set_message_ids(self, material_id: int, *, message_ids: Sequence[int]) -> None:
        """Record every message id of a multi-message material."""
        self.message_ids.append((material_id, tuple(message_ids)))


@dataclass
class FakeRuntimeConfig:
    """A runtime config table stand-in that records group id updates."""

    ids: list[int] = field(default_factory=list)

    def set_group_chat_id(self, chat_id: int) -> None:
        """Record the new group id."""
        self.ids.append(chat_id)


def config_with_group(tmp_config: Any) -> Any:
    """Return the shared test config with the group chat id filled in."""
    return dataclasses.replace(
        tmp_config,
        chats=ChatsConfig(group=GROUP, dms={"ania": 111111, "piotr": 222222}),
    )
