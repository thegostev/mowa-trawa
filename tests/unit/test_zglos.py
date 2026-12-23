"""Tests for ``/zglos <reason>``: the flagged set, the open talk, and the reply.

No network: the handler writes to a temp SQLite file and the Telegram message is a fake.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from babciobot.bot import handlers
from babciobot.coach.messages import ask_for_reason, thank_you
from babciobot.config import LearnerConfig
from babciobot.db import connect, init_db
from babciobot.db.error_reports import get_error_report, record_error_report
from tests.unit.test_bot import PRIVATE, SUPERGROUP, make_update


def make_zglos_context(config: Any, args: list[str] | None = None) -> Any:
    """A fake callback context carrying the command arguments."""
    bot_data = {
        handlers.CONFIG_KEY: config,
        handlers.STARTED_AT_KEY: datetime.now(tz=UTC),
    }
    return SimpleNamespace(
        application=SimpleNamespace(bot_data=bot_data), args=args or [], error=None
    )


def seed_learner_with_talk(config: Any) -> tuple[int, int, int]:
    """Create the learner, one posted material and its open talk; return their ids."""
    init_db(config.storage.db_path)
    conn = connect(config.storage.db_path)
    try:
        now = "2026-12-11T09:00:00+00:00"
        learner_id = int(
            conn.execute(
                "INSERT INTO learners (slug, display_name, dm_chat_id, created_at, updated_at) "
                "VALUES ('ania', 'Ania', 111111, ?, ?)",
                (now, now),
            ).lastrowid
        )
        material_id = int(
            conn.execute(
                "INSERT INTO materials (mode, content_json, status, created_at) "
                "VALUES ('flashcards', '{}', 'posted', ?)",
                (now,),
            ).lastrowid
        )
        talk_id = int(
            conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
                "VALUES (?, ?, ?, ?)",
                (learner_id, material_id, now, now),
            ).lastrowid
        )
        conn.commit()
    finally:
        conn.close()
    return learner_id, material_id, talk_id


def _reports(config: Any) -> list[Any]:
    """Return every stored error report, oldest first."""
    conn = connect(config.storage.db_path)
    try:
        rows = conn.execute("SELECT id FROM error_reports ORDER BY id").fetchall()
        return [get_error_report(conn, int(row["id"])) for row in rows]
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_zglos_with_reason_and_open_talk_stores_the_flag(configured_config: Any) -> None:
    """A report in a talk keeps the talk id and its material id."""
    learner_id, material_id, talk_id = seed_learner_with_talk(configured_config)
    update = make_update("/zglos dziwna forma", chat_id=111111, chat_type=PRIVATE)

    await handlers.zglos_command(
        update, make_zglos_context(configured_config, ["dziwna", "forma"])
    )

    reports = _reports(configured_config)
    assert len(reports) == 1
    report = reports[0]
    assert report is not None
    assert report.reason == "dziwna forma"
    assert report.learner_slug == "ania"
    assert report.learner_id == learner_id
    assert report.talk_id == talk_id
    assert report.material_id == material_id
    assert update.effective_message.replies == [thank_you("uk")]


@pytest.mark.asyncio
async def test_zglos_without_a_talk_stores_null_ids(configured_config: Any) -> None:
    """Usable any time: with no open talk the report still lands, with NULL links."""
    init_db(configured_config.storage.db_path)
    conn = connect(configured_config.storage.db_path)
    try:
        now = "2026-12-11T09:00:00+00:00"
        conn.execute(
            "INSERT INTO learners (slug, display_name, dm_chat_id, created_at, updated_at) "
            "VALUES ('ania', 'Ania', 111111, ?, ?)",
            (now, now),
        )
        conn.commit()
    finally:
        conn.close()
    update = make_update("/zglos zły rodzajnik", chat_id=111111, chat_type=PRIVATE)

    await handlers.zglos_command(update, make_zglos_context(configured_config, ["zły", "rodzajnik"]))

    report = _reports(configured_config)[0]
    assert report is not None
    assert report.talk_id is None and report.material_id is None


@pytest.mark.asyncio
async def test_zglos_without_a_reason_asks_and_stores_nothing(configured_config: Any) -> None:
    """A bare /zglos asks for the reason in the coach language."""
    seed_learner_with_talk(configured_config)
    update = make_update("/zglos", chat_id=111111, chat_type=PRIVATE)

    await handlers.zglos_command(update, make_zglos_context(configured_config))

    assert _reports(configured_config) == []
    assert update.effective_message.replies == [ask_for_reason("uk")]


@pytest.mark.asyncio
async def test_zglos_thanks_in_the_learners_coach_language(configured_config: Any) -> None:
    """A Polish-coach learner gets the Polish thank-you; the bot makes no LLM call."""
    config = dataclasses.replace(
        configured_config,
        learners={
            **configured_config.learners,
            "ania": LearnerConfig(key="ania", display_name="Ania", coach_language="pl"),
        },
    )
    seed_learner_with_talk(config)
    update = make_update("/zglos zły czas", chat_id=111111, chat_type=PRIVATE)

    await handlers.zglos_command(update, make_zglos_context(config, ["zły", "czas"]))

    assert update.effective_message.replies == [thank_you("pl")]


@pytest.mark.asyncio
async def test_zglos_in_the_group_points_to_the_dm_and_stores_nothing(
    configured_config: Any,
) -> None:
    """The flagged set is a DM thing; the group gets the one-line nudge."""
    seed_learner_with_talk(configured_config)
    update = make_update(
        "/zglos złe słowo", chat_id=-1001234567890, chat_type=SUPERGROUP
    )

    await handlers.zglos_command(update, make_zglos_context(configured_config, ["złe", "słowo"]))

    assert _reports(configured_config) == []
    assert update.effective_message.replies and "priv" in update.effective_message.replies[0]


def test_record_error_report_allows_an_open_free_talk(configured_config: Any) -> None:
    """A free chat has no material; the report keeps the talk id and a NULL material."""
    conn = connect(init_db(configured_config.storage.db_path))
    try:
        now = "2026-12-11T09:00:00+00:00"
        learner_id = int(
            conn.execute(
                "INSERT INTO learners (slug, display_name, created_at, updated_at) "
                "VALUES ('ania', 'Ania', ?, ?)",
                (now, now),
            ).lastrowid
        )
        talk_id = int(
            conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
                "VALUES (?, NULL, ?, ?)",
                (learner_id, now, now),
            ).lastrowid
        )
        conn.commit()

        report = record_error_report(
            conn, learner_slug="ania", reason="złe słowo", now_iso=now
        )

        assert report.talk_id == talk_id
        assert report.material_id is None
    finally:
        conn.close()


def test_record_error_report_bumps_the_open_talk_activity(configured_config: Any) -> None:
    """The repository picks the newest open talk and ignores closed ones."""
    conn = connect(init_db(configured_config.storage.db_path))
    try:
        now = "2026-12-11T09:00:00+00:00"
        learner_id = int(
            conn.execute(
                "INSERT INTO learners (slug, display_name, created_at, updated_at) "
                "VALUES ('ania', 'Ania', ?, ?)",
                (now, now),
            ).lastrowid
        )
        material_id = int(
            conn.execute(
                "INSERT INTO materials (mode, content_json, created_at) "
                "VALUES ('flashcards', '{}', ?)",
                (now,),
            ).lastrowid
        )
        talk_id = int(
            conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at, closed_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (learner_id, material_id, now, "2026-12-11T10:00:00+00:00", now),
            ).lastrowid
        )
        conn.commit()

        report = record_error_report(
            conn, learner_slug="ania", reason="  zła   końcówka  "
        )

        assert report.reason == "zła końcówka"
        assert report.learner_id == learner_id
        assert report.talk_id is None  # the only talk is closed
        assert report.material_id is None
        assert report.talk_id != talk_id
    finally:
        conn.close()
