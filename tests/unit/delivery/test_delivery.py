"""Tests for the delivery module: three kinds, the Discuss button, the store, dry-run.

No test here opens a socket: the Sender is a fake and the material store is a fake.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from babciobot.config import UNSET_CHAT_ID, ConfigError
from babciobot.db import connect, init_db
from babciobot.delivery import Delivery, DeliveryError, GroupMigrated, SpoilerPart
from babciobot.materials.models import MaterialStatus
from babciobot.materials.repository import MaterialsRepository
from tests.unit.delivery.fakes import (
    GROUP,
    FakeRuntimeConfig,
    FakeSender,
    FakeStore,
    config_with_group,
)


def _parts() -> tuple[SpoilerPart, ...]:
    """Three flashcards, one Telegram message each."""
    return (
        SpoilerPart(text="1. Я йду до школи.\n🇵🇱 Idę do szkoły.", hidden=("Idę do szkoły.",)),
        SpoilerPart(text="2. Мені треба працювати.\n🇵🇱 Mam dużo pracy.", hidden=("Mam dużo pracy.",)),
        SpoilerPart(text="3. Вона любить спорт.\n🇵🇱 Ona lubi sport.", hidden=("Ona lubi sport.",)),
    )


def _delivery(
    tmp_config: Any,
    *,
    sender: FakeSender | None = None,
    dry_run: bool = False,
    store: FakeStore | None = None,
    group_chat_id: int = GROUP,
) -> Delivery:
    """Build a Delivery wired to fakes, with a frozen clock."""
    return Delivery(
        config=config_with_group(tmp_config),
        sender=sender or FakeSender(),
        store=store or FakeStore(),
        group_chat_id=group_chat_id,
        now_iso=lambda: "2026-01-02T03:04:05+00:00",
        dry_run=dry_run,
    )


def _button(sender: FakeSender) -> Any:
    """Return the single inline button of the first send."""
    markup = sender.calls[0]["reply_markup"]
    return markup.inline_keyboard[0][0]


def test_post_text_escapes_html_and_adds_the_discuss_button(tmp_config: Any) -> None:
    """Plain text is HTML-escaped, sent to the group, and carries the Discuss deep link."""
    sender = FakeSender()
    result = _delivery(tmp_config, sender=sender).post_text(7, "Cześć <Ania> & Piotr")

    assert sender.calls[0]["chat_id"] == GROUP
    assert sender.calls[0]["parse_mode"] == "HTML"
    assert sender.calls[0]["text"] == "Cześć &lt;Ania&gt; &amp; Piotr"
    button = _button(sender)
    assert button.text == "💬 Discuss"
    assert button.url == "https://t.me/babciobot?start=m7"
    assert result.message_id == 101
    assert result.kind == "text" and result.material_id == 7


def test_post_photo_sends_the_file_with_an_escaped_caption(tmp_config: Any, tmp_path: Path) -> None:
    """A photo is sent with its caption and the same Discuss button."""
    photo = tmp_path / "scene.png"
    photo.write_bytes(b"not really a png")
    sender = FakeSender()
    result = _delivery(tmp_config, sender=sender).post_photo(8, photo, "Opisz <scenę>")

    assert sender.calls[0]["kind"] == "photo"
    assert sender.calls[0]["photo"] == photo
    assert sender.calls[0]["caption"] == "Opisz &lt;scenę&gt;"
    assert _button(sender).url == "https://t.me/babciobot?start=m8"
    assert result.message_id == 202 and result.kind == "photo"


def test_post_photo_accepts_raw_bytes(tmp_config: Any) -> None:
    """Image providers hand over bytes, so the photo need not be a file on disk."""
    sender = FakeSender()
    _delivery(tmp_config, sender=sender).post_photo(8, b"\x89PNG", "Opisz scenę")

    assert sender.calls[0]["photo"] == b"\x89PNG"
    assert _button(sender).url == "https://t.me/babciobot?start=m8"


def test_post_photo_rejects_a_missing_file(tmp_config: Any, tmp_path: Path) -> None:
    """A missing photo fails clearly before any Telegram call."""
    sender = FakeSender()
    with pytest.raises(DeliveryError, match="not found"):
        _delivery(tmp_config, sender=sender).post_photo(8, tmp_path / "missing.png", "x")
    assert sender.calls == []


def test_post_spoiler_wraps_hidden_parts_in_tg_spoiler(tmp_config: Any) -> None:
    """Hidden fragments become <tg-spoiler> blocks; the rest stays escaped plain text."""
    sender = FakeSender()
    result = _delivery(tmp_config, sender=sender).post_spoiler(
        9, "Odpowiedź: Ala ma kota & pies.", hidden=["Ala ma kota"]
    )

    assert sender.calls[0]["text"] == ("Odpowiedź: <tg-spoiler>Ala ma kota</tg-spoiler> &amp; pies.")
    assert _button(sender).url == "https://t.me/babciobot?start=m9"
    assert result.kind == "spoiler"


def test_post_spoiler_rejects_a_hidden_part_absent_from_the_text(tmp_config: Any) -> None:
    """A typo in the hidden parts is a clear error, not a silently visible answer."""
    with pytest.raises(ValueError, match="not found"):
        _delivery(tmp_config).post_spoiler(9, "Ala ma kota", hidden=["Piotr"])


def test_post_spoiler_series_sends_one_message_per_part(tmp_config: Any) -> None:
    """Each sentence is its own message, so one tap reveals only that answer."""
    sender = FakeSender()
    result = _delivery(tmp_config, sender=sender).post_spoiler_series(9, _parts())

    assert [call["kind"] for call in sender.calls] == ["text", "text", "text"]
    assert sender.calls[0]["text"] == ("1. Я йду до школи.\n🇵🇱 <tg-spoiler>Idę do szkoły.</tg-spoiler>")
    assert sender.calls[1]["text"].startswith("2. Мені треба працювати.")
    assert result.kind == "spoiler_series" and result.material_id == 9


def test_post_spoiler_series_puts_the_button_only_on_the_last_message(
    tmp_config: Any,
) -> None:
    """One Work button per card: the last message carries the Discuss deep link."""
    sender = FakeSender()
    result = _delivery(tmp_config, sender=sender).post_spoiler_series(9, _parts())

    assert sender.calls[0]["reply_markup"] is None
    assert sender.calls[1]["reply_markup"] is None
    markup = sender.calls[2]["reply_markup"]
    assert markup.inline_keyboard[0][0].url == "https://t.me/babciobot?start=m9"
    assert result.message_ids == (101, 102, 103)


def test_post_spoiler_series_records_the_first_id_then_all_ids(tmp_config: Any) -> None:
    """The first id lands on the material at once; the full list lands after the series."""
    store = FakeStore()
    _delivery(tmp_config, store=store).post_spoiler_series(9, _parts())

    assert [mark["group_message_id"] for mark in store.marks] == [101]
    assert store.message_ids == [(9, (101, 102, 103))]


def test_post_spoiler_series_mid_failure_keeps_the_first_id_and_says_what_was_sent(
    tmp_config: Any,
) -> None:
    """Message 1 stays posted, nothing is re-sent, and the error names the progress."""
    sender = FakeSender(fail_with=RuntimeError("flood control"), fail_on_call=2)
    store = FakeStore()

    with pytest.raises(DeliveryError, match=r"posted 1 of 3.*message_id=101"):
        _delivery(tmp_config, sender=sender, store=store).post_spoiler_series(9, _parts())

    assert [mark["group_message_id"] for mark in store.marks] == [101]
    assert store.message_ids == []


def test_post_spoiler_series_first_failure_stores_nothing(tmp_config: Any) -> None:
    """When message 1 fails the material stays 'created', so nothing is lost or marked."""
    sender = FakeSender(fail_with=RuntimeError("bad HTML"), fail_on_call=1)
    store = FakeStore()

    with pytest.raises(DeliveryError, match="posted 0 of 3.*still 'created'"):
        _delivery(tmp_config, sender=sender, store=store).post_spoiler_series(9, _parts())

    assert store.marks == [] and store.message_ids == []


def test_post_spoiler_series_validates_every_part_before_sending(tmp_config: Any) -> None:
    """A bad hidden fragment fails before the first message leaves."""
    sender = FakeSender()
    parts = (SpoilerPart(text="Ala ma kota", hidden=("Piotr",)),)

    with pytest.raises(ValueError, match="not found"):
        _delivery(tmp_config, sender=sender).post_spoiler_series(1, parts)
    assert sender.calls == []


def test_post_spoiler_series_needs_at_least_one_part(tmp_config: Any) -> None:
    """An empty series is a caller bug, not a silent no-op."""
    with pytest.raises(ValueError, match="at least one part"):
        _delivery(tmp_config).post_spoiler_series(1, ())


def test_post_spoiler_series_dry_run_renders_every_part_and_sends_nothing(
    tmp_config: Any,
) -> None:
    """Dry-run shows all N messages, with spoilers rendered, and touches no seam."""
    sender, store = FakeSender(), FakeStore()
    result = _delivery(tmp_config, sender=sender, store=store, dry_run=True).post_spoiler_series(4, _parts())

    assert sender.calls == [] and store.marks == [] and store.message_ids == []
    assert result.message_ids == ()
    assert len(result.texts) == 3
    assert "<tg-spoiler>" in result.texts[0]
    assert result.dry_run is True
    assert result.button_url == "https://t.me/babciobot?start=m4"


def test_mark_posted_stores_the_telegram_message_id(tmp_config: Any) -> None:
    """Success records the message id through the injected store."""
    store = FakeStore()
    _delivery(tmp_config, store=store).post_text(5, "hello")

    assert store.marks == [{"material_id": 5, "group_message_id": 101, "now_iso": "2026-01-02T03:04:05+00:00"}]


def test_real_materials_repository_stores_the_message_id(tmp_config: Any, tmp_path: Path) -> None:
    """The materials repository satisfies the injected protocol end to end."""
    conn = connect(init_db(tmp_path / "bot.db"))
    try:
        repo = MaterialsRepository(conn)
        material = repo.create(
            mode="template", group_slug="ania-piotr", content_json="{}", now_iso="2026-01-01T00:00:00+00:00"
        )
        delivery = Delivery(
            config=config_with_group(tmp_config),
            sender=FakeSender(),
            store=repo,
            group_chat_id=GROUP,
            now_iso=lambda: "2026-01-02T03:04:05+00:00",
        )
        delivery.post_text(material.id, "hello")

        stored = repo.get(material.id)
        assert stored is not None
        assert stored.status is MaterialStatus.POSTED
        assert stored.group_message_id == 101
        assert stored.posted_at == "2026-01-02T03:04:05+00:00"
    finally:
        conn.close()


def test_dry_run_sends_nothing_and_returns_the_rendered_message(tmp_config: Any) -> None:
    """Dry-run previews the rendered HTML and button but calls neither sender nor store."""
    sender, store = FakeSender(), FakeStore()
    result = _delivery(tmp_config, sender=sender, store=store, dry_run=True).post_spoiler(
        4, "Ala <ma> kota", hidden=["ma"]
    )

    assert sender.calls == []
    assert store.marks == []
    assert result.message_id is None
    assert result.dry_run is True
    assert result.text == "Ala &lt;<tg-spoiler>ma</tg-spoiler>&gt; kota"
    assert result.button_url == "https://t.me/babciobot?start=m4"


def test_send_failure_is_wrapped_and_does_not_mark_posted(tmp_config: Any) -> None:
    """A Telegram failure raises DeliveryError with the cause and leaves the store alone."""
    store = FakeStore()
    delivery = _delivery(tmp_config, sender=FakeSender(fail_with=RuntimeError("network down")), store=store)

    with pytest.raises(DeliveryError, match="network down"):
        delivery.post_text(3, "hello")
    assert store.marks == []


def test_mark_posted_false_is_a_failure(tmp_config: Any) -> None:
    """A material not in 'created' status means the id was not recorded — fail loudly."""
    store = FakeStore(result=False)
    with pytest.raises(DeliveryError, match="not in 'created' status"):
        _delivery(tmp_config, store=store).post_text(3, "hello")


def test_store_exception_is_wrapped_with_the_message_id(tmp_config: Any) -> None:
    """A store that raises after a successful send is a DeliveryError naming the id."""

    class ExplodingStore:
        def mark_posted(self, material_id: int, *, group_message_id: int, now_iso: str) -> bool:
            raise RuntimeError("database is locked")

    with pytest.raises(DeliveryError, match="message_id=101.*database is locked"):
        _delivery(tmp_config, store=ExplodingStore()).post_text(3, "hello")


def test_group_migration_updates_runtime_config_logs_and_fails(tmp_config: Any, caplog: Any) -> None:
    """migrate_to_chat_id: record the new id, log it loudly, and fail clearly."""
    runtime = FakeRuntimeConfig()
    delivery = Delivery(
        config=config_with_group(tmp_config),
        sender=FakeSender(fail_with=GroupMigrated(-100999)),
        store=FakeStore(),
        group_chat_id=GROUP,
        runtime_config=runtime,
        now_iso=lambda: "2026-01-02T03:04:05+00:00",
    )

    with caplog.at_level(logging.ERROR), pytest.raises(GroupMigrated) as info:
        delivery.post_text(3, "hello")

    assert info.value.new_chat_id == -100999
    assert runtime.ids == [-100999]
    assert "-100999" in caplog.text
    assert "config.toml" in caplog.text


def test_unset_group_chat_id_is_a_config_error(tmp_config: Any) -> None:
    """A Delivery cannot be built without the group chat id."""
    with pytest.raises(ConfigError, match="group"):
        Delivery(
            config=tmp_config,
            sender=FakeSender(),
            store=FakeStore(),
            group_chat_id=UNSET_CHAT_ID,
        )


def test_delivery_posts_to_the_injected_group_chat(tmp_config: Any) -> None:
    """The chat is the group the run chose, not a global default (LAG-1201)."""
    sender = FakeSender()
    _delivery(tmp_config, sender=sender, group_chat_id=-100777).post_text(1, "hello")

    assert sender.calls[0]["chat_id"] == -100777


def test_from_config_uses_the_configured_token(tmp_config: Any, monkeypatch: Any) -> None:
    """The convenience constructor resolves the token and wires the same sender seam."""
    import babciobot.delivery.delivery as delivery_module

    sender = FakeSender()
    captured: dict[str, str] = {}

    def factory(token: str) -> FakeSender:
        captured["token"] = token
        return sender

    monkeypatch.setattr(delivery_module, "TelegramSender", factory)
    monkeypatch.setattr(delivery_module, "get_bot_token", lambda config: "123:fake")

    built = Delivery.from_config(config_with_group(tmp_config), FakeStore(), group_chat_id=GROUP)
    built.post_text(1, "hello")

    assert captured["token"] == "123:fake"
    assert sender.calls[0]["text"] == "hello"
