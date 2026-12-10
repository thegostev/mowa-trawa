"""Fakes for the delivery tests: no socket, no real material store, no clock."""

from __future__ import annotations

import dataclasses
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

    def __init__(self, *, fail_with: BaseException | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._fail_with = fail_with

    def send_message(
        self, chat_id: int, text: str, *, parse_mode: str, reply_markup: Any
    ) -> FakeSent:
        """Record a text send and return a fixed message id."""
        if self._fail_with is not None:
            raise self._fail_with
        self.calls.append(
            {
                "kind": "text",
                "chat_id": chat_id,
                "text": text,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            }
        )
        return FakeSent(message_id=101)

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
        if self._fail_with is not None:
            raise self._fail_with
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
    """A material store that records mark_posted calls."""

    marks: list[dict[str, Any]] = field(default_factory=list)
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
