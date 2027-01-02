"""Tests for babciobot.bot — handlers, /status, and chat gating.

Telegram is fully mocked: no token, no network, no event loop beyond the one
``pytest-asyncio`` provides for the handler coroutines. The fakes only carry the attributes
the handlers actually touch, which is the point of keeping the handlers thin.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from babciobot.bot import coaching, handlers
from babciobot.bot.app import PING_TASK_KEY, build_application, init_database, log_startup_state
from babciobot.bot.healthcheck import LivenessBot
from babciobot.bot.logging_setup import configure_logging
from babciobot.bot.status import check_database, collect_status
from babciobot.coach.messages import (
    ask_on_return,
    coach_failed,
    free_talk_opened,
    pronunciation_coach,
    talk_opened,
    voice_busy,
    voice_too_long,
)
from babciobot.db import SCHEMA_VERSION, connect, schema_version
from babciobot.db.learners import ensure_learner
from babciobot.db.messages import record_message, talk_id_for_message
from babciobot.db.pending import PENDING_DM_KEY_PREFIX
from babciobot.delivery.markdown import markdown_to_html
from babciobot.llm import LlmClientError
from babciobot.materials import MaterialsRepository
from babciobot.speech import SpeechNumbers, TranscriberBusy
from tests.unit.conftest import make_config

PRIVATE = "private"
SUPERGROUP = "supergroup"


class FakeMessage:
    """Stand-in for telegram.Message: records what the handler replied."""

    _next_message_id = 500

    def __init__(self, text: str, *, reply_to_message: Any = None) -> None:
        self.text = text
        self.reply_to_message = reply_to_message
        self.replies: list[str] = []
        self.parse_modes: list[str | None] = []
        self.reply_markups: list[Any] = []
        self.sent_message_ids: list[int] = []

    async def reply_text(self, text: str, **kwargs: Any) -> Any:
        self.replies.append(text)
        self.parse_modes.append(kwargs.get("parse_mode"))
        self.reply_markups.append(kwargs.get("reply_markup"))
        FakeMessage._next_message_id += 1
        message_id = FakeMessage._next_message_id
        self.sent_message_ids.append(message_id)
        return SimpleNamespace(message_id=message_id)


def make_update(
    text: str,
    *,
    chat_id: int,
    chat_type: str,
    reply_to_bot: bool = False,
    reply_to_message_id: int | None = None,
) -> Any:
    """Build a minimal fake Update carrying one text message."""
    replied = None
    if reply_to_bot:
        replied = SimpleNamespace(
            from_user=SimpleNamespace(is_bot=True, username="babciobot"),
            message_id=reply_to_message_id,
        )
    message = FakeMessage(text, reply_to_message=replied)
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=chat_id, type=chat_type, title="grupa"),
        effective_message=message,
        effective_user=SimpleNamespace(id=42, is_bot=False, username="ania"),
    )


def make_context(
    config: Any,
    started_at: datetime | None = None,
    *,
    args: tuple[str, ...] = (),
    bot: Any = None,
) -> Any:
    """Build a fake CallbackContext exposing only what the handlers touch."""
    bot_data = {
        handlers.CONFIG_KEY: config,
        handlers.STARTED_AT_KEY: started_at or datetime.now(tz=UTC),
    }
    return SimpleNamespace(
        application=SimpleNamespace(bot_data=bot_data),
        error=None,
        args=list(args),
        bot=bot,
    )


# --------------------------------------------------------------------------- gating


def test_bootstrap_mode_when_no_ids_configured(tmp_config):
    assert handlers.is_bootstrap_mode(tmp_config)
    # Anything is served while the ids are unknown — that is how they get captured.
    assert handlers.chat_allowed(tmp_config, 999)


def test_allowlist_active_once_any_id_configured(configured_config):
    assert not handlers.is_bootstrap_mode(configured_config)
    assert handlers.chat_allowed(configured_config, 111111)
    assert handlers.chat_allowed(configured_config, -1001234567890)
    assert not handlers.chat_allowed(configured_config, 987654)


@pytest.mark.asyncio
async def test_unknown_chat_is_ignored_silently(configured_config):
    update = make_update("cześć", chat_id=987654, chat_type=PRIVATE)
    await handlers.coach_message(update, make_context(configured_config))
    assert update.effective_message.replies == []


@pytest.mark.asyncio
async def test_unknown_chat_gets_no_status_either(configured_config):
    update = make_update("/status", chat_id=987654, chat_type=SUPERGROUP)
    await handlers.status_command(update, make_context(configured_config))
    assert update.effective_message.replies == []


# ------------------------------------------------------------ echo under privacy mode


@pytest.mark.parametrize(
    "text,expected",
    [("Ja jest w domu", "Echo: Ja jest w domu"), ("  spacje  ", "Echo: spacje")],
)
def test_compose_echo_dm_echoes_everything(text, expected):
    assert compose(text, PRIVATE) == expected


def compose(text: str, chat_type: str, *, reply_to_bot: bool = False) -> str | None:
    """Shorthand for compose_echo with the shipped bot username."""
    return handlers.compose_echo(
        text, chat_type=chat_type, bot_username="babciobot", reply_to_bot=reply_to_bot
    )


def test_compose_echo_group_ignores_unaddressed_chatter():
    # Privacy mode means Telegram normally never delivers this; the code refuses anyway,
    # so flipping privacy mode off cannot turn the bot into a group parrot.
    assert compose("Piotr, jak leci?", SUPERGROUP) is None


def test_compose_echo_group_answers_a_mention():
    reply = compose("@babciobot ile dni do egzaminu", SUPERGROUP)
    assert reply is not None
    assert reply.startswith("Echo: ile dni do egzaminu")
    assert "priv" in reply  # points drills back to the DM


def test_compose_echo_group_answers_a_reply_to_the_bot():
    reply = compose("a co z tym?", SUPERGROUP, reply_to_bot=True)
    assert reply is not None and reply.startswith("Echo: a co z tym?")


def test_compose_echo_group_bare_mention_still_answers():
    assert compose("@babciobot", SUPERGROUP) == (
        "Jestem tutaj. Ćwiczenia robimy na priv — napisz do mnie w DM."
    )


def test_compose_echo_empty_dm_message_is_silent():
    assert compose("   ", PRIVATE) is None


def test_strip_bot_mention_removes_only_the_mention():
    assert handlers.strip_bot_mention("@babciobot ile dni", "babciobot") == "ile dni"
    assert handlers.strip_bot_mention("@Babciobot, ile dni", "babciobot") == "ile dni"
    assert handlers.strip_bot_mention("ile dni", "babciobot") == "ile dni"


def test_is_addressed_to_bot():
    assert handlers.is_addressed_to_bot("hej @babciobot", "babciobot")
    assert handlers.is_addressed_to_bot("hej", "babciobot", reply_to_bot=True)
    assert not handlers.is_addressed_to_bot("hej", "babciobot")


@pytest.mark.parametrize(
    "text",
    [
        "@babciobot",
        "hej @babciobot jak leci",
        "@babciobot, cześć",
        "@BabcioBot pomóż",
        "(@babciobot)",
    ],
)
def test_a_real_mention_is_recognised(text):
    assert handlers.is_addressed_to_bot(text, "babciobot")


@pytest.mark.parametrize(
    "text",
    [
        "hej @babciobot2 jak leci",  # a different bot in the same group
        "@babciobotics ma nowy model",
        "@nie_babciobot",
        "napisz babciobot",  # no @ at all
    ],
)
def test_another_bots_mention_does_not_address_this_one(text):
    """A substring test made @babciobot answer messages meant for @babciobot2."""
    assert not handlers.is_addressed_to_bot(text, "babciobot")


def test_group_echo_ignores_a_message_addressed_to_another_bot():
    assert (
        handlers.compose_echo(
            "@babciobot2 przetłumacz to", chat_type=SUPERGROUP, bot_username="babciobot"
        )
        is None
    )


@pytest.mark.asyncio
async def test_bootstrap_dm_still_echoes_before_a_learner_is_configured(tmp_config):
    """With no chat ids there is no learner to coach; the FYR-183 echo keeps working."""
    update = make_update("Ja jest w domu", chat_id=555, chat_type=PRIVATE)
    await handlers.coach_message(update, make_context(tmp_config))
    assert update.effective_message.replies == ["Echo: Ja jest w domu"]


@pytest.mark.asyncio
async def test_coach_message_stays_quiet_in_group_when_not_addressed(configured_config):
    update = make_update("Piotr, jak leci?", chat_id=-1001234567890, chat_type=SUPERGROUP)
    await handlers.coach_message(update, make_context(configured_config))
    assert update.effective_message.replies == []


@pytest.mark.asyncio
async def test_coach_message_replies_in_group_when_mentioned(configured_config):
    update = make_update("@babciobot hej", chat_id=-1001234567890, chat_type=SUPERGROUP)
    await handlers.coach_message(update, make_context(configured_config))
    assert update.effective_message.replies and "Echo: hej" in update.effective_message.replies[0]


class FakeVoiceFile:
    """A downloaded Telegram file that writes a dummy OGG."""

    async def download_to_drive(self, path: Any) -> None:
        """Write bytes where the handler expects the note."""
        Path(path).write_bytes(b"fake-ogg")


class FakeBot:
    """The one Telegram method the voice handler needs."""

    async def get_file(self, file_id: str) -> FakeVoiceFile:
        """Return a fake downloadable file."""
        return FakeVoiceFile()


def make_voice_update(
    *,
    chat_id: int,
    chat_type: str,
    duration: int = 10,
    reply_to_bot: bool = False,
    reply_to_message_id: int | None = None,
) -> Any:
    """Build a minimal fake Update carrying one Telegram voice note."""
    replied = None
    if reply_to_bot:
        replied = SimpleNamespace(
            from_user=SimpleNamespace(is_bot=True, username="babciobot"),
            message_id=reply_to_message_id,
        )
    message = FakeMessage("", reply_to_message=replied)
    message.voice = SimpleNamespace(file_id="voice-1", duration=duration)
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=chat_id, type=chat_type, title="grupa"),
        effective_message=message,
        effective_user=SimpleNamespace(id=42, is_bot=False, username="ania"),
    )


@pytest.mark.asyncio
async def test_voice_note_is_transcribed_and_answered(configured_config, monkeypatch):
    """The transcript is the learner's turn; the speech numbers travel to the coach."""
    numbers = SpeechNumbers(90.0, 1, 2, 20.0)
    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        handlers,
        "transcribe_voice",
        lambda config, ogg, wav: ("Opisuję obrazek.", numbers),
    )
    monkeypatch.setattr(handlers, "pronunciation_hint", lambda config, wav, language: None)

    def fake_handle_dm(config, learner, chat_id, text, *, voice=None):
        seen.update(text=text, voice=voice)
        return coaching.CoachAnswer("Poprawka: Opisuję zdjęcie.", talk_id=1, message_row_id=None)

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)
    update = make_voice_update(chat_id=111111, chat_type=PRIVATE)

    await handlers.voice_message(
        update, make_context(configured_config, bot=FakeBot())
    )

    assert update.effective_message.replies == ["Poprawka: Opisuję zdjęcie."]
    assert seen == {"text": "Opisuję obrazek.", "voice": numbers}


@pytest.mark.asyncio
async def test_pronunciation_hint_is_a_separate_labeled_message(
    configured_config, monkeypatch
):
    """The hint is not the coach's answer: it goes out afterwards, marked as the coach."""
    numbers = SpeechNumbers(90.0, 1, 2, 20.0)
    monkeypatch.setattr(
        handlers,
        "transcribe_voice",
        lambda config, ogg, wav: ("Opisuję obrazek.", numbers),
    )
    monkeypatch.setattr(
        handlers,
        "handle_dm",
        lambda *args, **kwargs: coaching.CoachAnswer(
            "Poprawka: Opisuję zdjęcie.", talk_id=1, message_row_id=None
        ),
    )
    monkeypatch.setattr(
        handlers,
        "pronunciation_hint",
        lambda config, wav, language: "Pracuj nad końcówką -ę.",
    )
    update = make_voice_update(chat_id=111111, chat_type=PRIVATE)

    await handlers.voice_message(
        update, make_context(configured_config, bot=FakeBot())
    )

    assert update.effective_message.replies == [
        "Poprawka: Opisuję zdjęcie.",
        markdown_to_html(
            pronunciation_coach("Pracuj nad końcówką -ę.", "uk")
        ),
    ]


@pytest.mark.asyncio
async def test_voice_in_group_points_to_the_dm(configured_config):
    """Drills stay in the DM; a group voice note gets the one nudge line."""
    update = make_voice_update(
        chat_id=-1001234567890, chat_type=SUPERGROUP
    )

    await handlers.voice_message(
        update, make_context(configured_config, bot=FakeBot())
    )

    assert update.effective_message.replies == [handlers._GROUP_NUDGE]


@pytest.mark.asyncio
async def test_voice_over_the_limit_is_refused_before_download(configured_config):
    """A note over 3 minutes gets the 'send it in parts' line, no download."""
    update = make_voice_update(
        chat_id=111111, chat_type=PRIVATE, duration=181
    )

    await handlers.voice_message(
        update, make_context(configured_config, bot=FakeBot())
    )

    assert update.effective_message.replies == [voice_too_long(180, "uk")]


@pytest.mark.asyncio
async def test_a_busy_transcriber_gets_one_line(configured_config, monkeypatch):
    """Superwhisper in use is a retry, not an error the learner has to decode."""
    def busy(config, ogg, wav):
        raise TranscriberBusy("lock held")

    monkeypatch.setattr(handlers, "transcribe_voice", busy)
    update = make_voice_update(chat_id=111111, chat_type=PRIVATE)

    await handlers.voice_message(
        update, make_context(configured_config, bot=FakeBot())
    )

    assert update.effective_message.replies == [voice_busy("uk")]


@pytest.mark.asyncio
async def test_voice_from_an_unregistered_dm_is_ignored(tmp_config):
    """Bootstrap mode has no learner; a voice note is not echoed back."""
    update = make_voice_update(chat_id=555, chat_type=PRIVATE)

    await handlers.voice_message(update, make_context(tmp_config, bot=FakeBot()))

    assert update.effective_message.replies == []


@pytest.mark.asyncio
async def test_start_reports_the_chat_id(tmp_config):
    """/start prints the chat id — this is how FYR-180 captures the three ids."""
    update = make_update("/start", chat_id=555, chat_type=PRIVATE)
    await handlers.start_command(update, make_context(tmp_config))
    text = update.effective_message.replies[0]
    assert "555" in text
    # The retired vocabulary must not come back through the handshake text.
    assert "sesje" not in text and "T-07" not in text


def test_parse_start_material_reads_the_work_button_payload():
    assert handlers.parse_start_material(("m7",)) == 7
    assert handlers.parse_start_material(()) is None
    assert handlers.parse_start_material(("7",)) is None
    assert handlers.parse_start_material(("m7x",)) is None


def _posted_material(config: Any) -> int:
    """Initialise the database and store one flashcards material; return its id."""
    init_database(config)
    conn = connect(config.storage.db_path)
    try:
        material = MaterialsRepository(conn).create(
            mode="flashcards",
            group_slug="ania-piotr",
            content_json="{}",
            answer_key_json=None,
            now_iso="2026-12-10T09:00:00+00:00",
        )
    finally:
        conn.close()
    return material.id


def _talks(config: Any) -> list[sqlite3.Row]:
    """Return every talks row, oldest first."""
    conn = connect(config.storage.db_path)
    try:
        return conn.execute("SELECT id, material_id, closed_at FROM talks ORDER BY id").fetchall()
    finally:
        conn.close()


async def _tap_work_button(config: Any, material_id: int, *, chat_id: int = 111111) -> Any:
    """Send the Work button's ``/start m<id>`` payload as one learner."""
    update = make_update(f"/start m{material_id}", chat_id=chat_id, chat_type=PRIVATE)
    await handlers.start_command(
        update, make_context(config, args=(f"m{material_id}",))
    )
    return update


@pytest.mark.asyncio
async def test_start_with_a_material_opens_the_talk_and_names_it(configured_config):
    """The Work button opens the talk with no questions asked, in one short line."""
    material_id = _posted_material(configured_config)

    update = await _tap_work_button(configured_config, material_id)

    talks = _talks(configured_config)
    assert len(talks) == 1 and talks[0]["material_id"] == material_id
    assert talks[0]["closed_at"] is None
    reply = update.effective_message.replies[0]
    assert f"#{material_id}" in reply
    assert "флешкартки" in reply  # coach language: Ukrainian by default


@pytest.mark.asyncio
async def test_the_same_work_button_twice_reopens_the_same_talk(configured_config):
    """Tapping again brings the talk back with its history: one row, still open."""
    material_id = _posted_material(configured_config)

    await _tap_work_button(configured_config, material_id)
    await _tap_work_button(configured_config, material_id)

    assert len(_talks(configured_config)) == 1


@pytest.mark.asyncio
async def test_another_materials_work_button_moves_the_open_talk(configured_config):
    """A learner has at most one open talk (ADR 0003)."""
    first = _posted_material(configured_config)
    second = _posted_material(configured_config)

    await _tap_work_button(configured_config, first)
    await _tap_work_button(configured_config, second)

    talks = _talks(configured_config)
    assert [row["material_id"] for row in talks] == [first, second]
    assert talks[0]["closed_at"] is not None
    assert talks[1]["closed_at"] is None


@pytest.mark.asyncio
async def test_start_with_an_unknown_material_opens_no_talk(configured_config):
    init_database(configured_config)

    update = await _tap_work_button(configured_config, 999)

    assert _talks(configured_config) == []
    assert "Не бачу" in update.effective_message.replies[0]


@pytest.mark.asyncio
async def test_plain_start_never_falls_back_to_the_latest_material(configured_config):
    """A DM with no Work button tap gets the handshake, not the newest material."""
    _posted_material(configured_config)

    update = make_update("/start", chat_id=111111, chat_type=PRIVATE)
    await handlers.start_command(update, make_context(configured_config))

    assert _talks(configured_config) == []
    assert "111111" in update.effective_message.replies[0]


def test_parse_start_free_reads_the_free_chat_payload():
    assert handlers.parse_start_free(("f",)) is True
    assert handlers.parse_start_free(()) is False
    assert handlers.parse_start_free(("m7",)) is False
    assert handlers.parse_start_free(("ff",)) is False


async def _start_free(config: Any, *, chat_id: int = 111111) -> Any:
    """Send the free chat's ``/start f`` payload as one learner."""
    update = make_update("/start f", chat_id=chat_id, chat_type=PRIVATE)
    await handlers.start_command(update, make_context(config, args=("f",)))
    return update


@pytest.mark.asyncio
async def test_start_f_opens_the_free_chat(configured_config):
    """``/start f`` opens a talk with no material and says so in one line."""
    init_database(configured_config)

    update = await _start_free(configured_config)

    talks = _talks(configured_config)
    assert len(talks) == 1
    assert talks[0]["material_id"] is None and talks[0]["closed_at"] is None
    assert update.effective_message.replies == [free_talk_opened("uk")]


@pytest.mark.asyncio
async def test_start_f_closes_a_material_talk_and_reuses_the_same_free_chat(configured_config):
    material_id = _posted_material(configured_config)
    await _tap_work_button(configured_config, material_id)

    await _start_free(configured_config)
    await _start_free(configured_config)

    talks = _talks(configured_config)
    assert [row["material_id"] for row in talks] == [material_id, None]
    assert talks[0]["closed_at"] is not None
    assert talks[1]["closed_at"] is None


# --------------------------------------------------------------------------- /status


@pytest.mark.asyncio
async def test_status_without_chat_ids_says_so(tmp_config):
    update = make_update("/status", chat_id=777, chat_type=PRIVATE)
    await handlers.status_command(update, make_context(tmp_config))
    text = update.effective_message.replies[0]
    assert "NOT CONFIGURED" in text
    assert "bootstrap" in text
    assert "this chat: 777" in text  # so Ania can copy the id straight out
    assert "anchors" not in text


@pytest.mark.asyncio
async def test_status_with_chat_ids_reports_them(configured_config):
    update = make_update("/status", chat_id=111111, chat_type=PRIVATE)
    await handlers.status_command(update, make_context(configured_config))
    text = update.effective_message.replies[0]
    assert "NOT CONFIGURED" not in text
    assert "bootstrap" not in text
    assert "-1001234567890" in text
    assert "this chat: 111111 (Ania DM)" in text
    assert "correction=fake-model" in text and "grading=fake-grader" in text


def test_status_report_fields(configured_config):
    started = datetime(2026, 8, 13, 6, 0, tzinfo=UTC)
    now = started + timedelta(days=1, hours=2, minutes=3, seconds=4)
    report = collect_status(configured_config, started_at=started, now=now)
    assert report.uptime == timedelta(days=1, hours=2, minutes=3, seconds=4)
    assert "1d 02:03:04" in report.as_text()
    assert not report.bootstrap_mode
    assert {c.name for c in report.chats} == {"group", "ania", "piotr"}
    assert report.db_ok is False  # the temp db does not exist yet
    assert "missing" in report.db_detail
    assert report.log_path.name == "bot.log"
    assert report.run_mode_log_path.name == "run-mode.log"


def test_status_reports_a_reachable_database(tmp_path):
    config = make_config(tmp_path, group=-100, ania=1, piotr=2)
    config.storage.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.storage.db_path)
    conn.execute("create table learners (id integer primary key)")
    conn.commit()
    conn.close()

    ok, detail = check_database(config.storage.db_path)
    assert ok and "1 tables" in detail
    report = collect_status(config, started_at=datetime.now(tz=UTC))
    assert report.db_ok
    assert "database: ok" in report.as_text()


@pytest.mark.asyncio
async def test_bootstrap_status_does_not_leak_paths_or_model_ids(tmp_config):
    """In bootstrap mode /status answers *anyone* — so it must not tell a stranger where
    the bot lives, what it stores or what it costs. The chat id, which is the whole point
    of bootstrap mode, stays."""
    update = make_update("/status", chat_id=777, chat_type=PRIVATE)
    await handlers.status_command(update, make_context(tmp_config))
    text = update.effective_message.replies[0]

    assert "this chat: 777" in text  # id capture still works — FYR-180 depends on it
    assert "bootstrap" in text
    assert str(tmp_config.storage.db_path) not in text
    assert str(tmp_config.logs.dir) not in text
    assert "fake-model" not in text and "fake-grader" not in text
    assert "2 configured" in text


def test_configured_status_still_shows_the_operational_detail(configured_config):
    """The redaction is bootstrap-only; once the allowlist is live the report is full."""
    text = collect_status(configured_config, started_at=datetime.now(tz=UTC)).as_text()
    assert str(configured_config.storage.db_path) in text
    assert str(configured_config.logs.dir) in text
    assert "correction=fake-model" in text


def test_check_database_handles_a_path_with_uri_metacharacters(tmp_path):
    """`file:{path}?mode=ro` breaks on a directory named e.g. 'babcio (v2)?draft'."""
    awkward = tmp_path / "babcio (v2)?draft#1"
    awkward.mkdir()
    db = awkward / "bot.db"
    conn = sqlite3.connect(db)
    conn.execute("create table learners (id integer primary key)")
    conn.commit()
    conn.close()

    ok, detail = check_database(db)
    assert ok and "1 tables" in detail


def test_check_database_does_not_create_the_file(tmp_path):
    missing = tmp_path / "nope.db"
    ok, detail = check_database(missing)
    assert not ok and "missing" in detail
    assert not missing.exists()


# ------------------------------------------------------------------ database start-up


def test_init_database_creates_the_schema_before_polling(tmp_config):
    """Nothing used to call init_db at boot, so /status reported a missing file forever."""
    path = init_database(tmp_config)
    assert path == tmp_config.storage.db_path
    assert path.exists()

    with connect(path) as conn:
        assert schema_version(conn) == SCHEMA_VERSION


# --------------------------------------------------------------- wiring and logging


def test_build_application_registers_handlers(configured_config):
    app = build_application(configured_config, "123456:fake-token-for-tests")
    registered = [type(h).__name__ for group in app.handlers.values() for h in group]
    assert registered.count("CommandHandler") == 7
    # Text goes to the coaching loop; voice goes to the transcription handler (LAG-1171).
    assert registered.count("MessageHandler") == 2
    assert app.bot_data[handlers.CONFIG_KEY] is configured_config
    assert app.error_handlers


def test_build_application_uses_a_liveness_bot_and_starts_the_ping_in_post_init(
    configured_config,
):
    """LAG-1216: the bot records poll liveness, and the ping task is handed to post_init."""
    app = build_application(configured_config, "123456:fake-token-for-tests")
    assert isinstance(app.bot, LivenessBot)
    assert app.bot.poll_liveness.is_fresh(300) is False  # nothing polled yet
    assert callable(app.post_init)  # run_polling calls it once initialise() succeeded
    assert PING_TASK_KEY not in app.bot_data  # the task starts when the application runs


def test_build_application_keeps_the_long_poll_read_timeout(configured_config):
    """The long poll holds up to poll_timeout_seconds; the bot's fetch request must too."""
    app = build_application(configured_config, "123456:fake-token-for-tests")
    # Bot._request is (get_updates_request, request); the fetch client's read timeout is
    # what the builder's get_updates_read_timeout configured before the liveness bot.
    assert app.bot._request[0]._client.timeout.read == float(
        configured_config.telegram.poll_timeout_seconds
    )


def test_log_startup_state_warns_about_missing_ids(tmp_config, caplog):
    with caplog.at_level("WARNING"):
        log_startup_state(tmp_config)
    assert "bootstrap mode" in caplog.text
    assert "group" in caplog.text


def test_log_startup_state_is_quiet_when_configured(configured_config, caplog):
    with caplog.at_level("WARNING"):
        log_startup_state(configured_config)
    assert caplog.text == ""


def test_configure_logging_creates_a_rotating_file(tmp_config):
    path = configure_logging(tmp_config, console=False)
    assert path == tmp_config.logs.dir / "bot.log"
    assert path.parent.is_dir()
    # Idempotent: a second call must not double every log line.
    before = len(__import__("logging").getLogger().handlers)
    configure_logging(tmp_config, console=False)
    assert len(__import__("logging").getLogger().handlers) == before


class _FakeStderr:
    """Minimal stderr stand-in with a settable ``isatty()`` answer."""

    def __init__(self) -> None:
        self.tty = False

    def isatty(self) -> bool:
        return self.tty

    def write(self, s: str) -> int:
        return len(s)

    def flush(self) -> None:
        return None


def _stderr_handlers() -> list[Any]:
    """Return configure_logging's stderr handlers.

    Only this project's stream handlers carry the MaskingFormatter; pytest's own
    capture handler does not, and it appears and disappears per test phase.
    """
    import logging
    from logging.handlers import RotatingFileHandler

    from babciobot.logmask import MaskingFormatter

    return [
        h
        for h in logging.getLogger().handlers
        if isinstance(h, logging.StreamHandler)
        and not isinstance(h, RotatingFileHandler)
        and isinstance(h.formatter, MaskingFormatter)
    ]


@pytest.fixture
def fresh_stderr_handlers():
    """Strip this project's stderr handlers from the root logger.

    They are process-global, so earlier tests' leftovers would leak into these
    assertions; ``Logger.removeHandler`` is silent about absent handlers.
    """
    import logging

    from babciobot.bot import logging_setup

    root = logging.getLogger()
    tags = {logging_setup._STREAM_TAG}

    def sweep() -> None:
        for handler in list(root.handlers):
            if getattr(handler, "name", None) in tags:
                root.removeHandler(handler)
                handler.close()

    sweep()
    yield
    sweep()


def test_stderr_handler_is_warning_only_without_a_tty(tmp_config, monkeypatch, fresh_stderr_handlers):
    """LAG-1222: under launchd (no TTY) stderr carries WARNING and up only.

    The file log stays the full copy; ``launchd.err.log`` keeps startup errors and
    tracebacks instead of mirroring every INFO line.
    """
    import logging

    fake = _FakeStderr()
    fake.tty = False
    monkeypatch.setattr("sys.stderr", fake)
    configure_logging(tmp_config, console=True)
    errs = _stderr_handlers()
    assert len(errs) == 1
    assert errs[0].level == logging.WARNING


def test_stderr_handler_takes_the_full_level_on_a_tty(tmp_config, monkeypatch, fresh_stderr_handlers):
    """LAG-1222: a hand-run in a terminal still shows every line (no extra level)."""
    import logging

    fake = _FakeStderr()
    fake.tty = True
    monkeypatch.setattr("sys.stderr", fake)
    configure_logging(tmp_config, console=True)
    errs = _stderr_handlers()
    assert len(errs) == 1
    assert errs[0].level == logging.NOTSET


def test_console_false_leaves_stderr_without_a_handler(tmp_config, fresh_stderr_handlers):
    """``--quiet`` means the file only: no stderr handler is attached at all."""
    configure_logging(tmp_config, console=False)
    assert _stderr_handlers() == []


# ------------------------------------------------------- private-chat coaching loop


class FakeCoachLlm:
    """Stand-in for ``LLMClient``: records calls and returns one fixed answer."""

    def __init__(self, answer: str = "Spróbuj: Idę do sklepu.", error: Exception | None = None) -> None:
        self.answer = answer
        self.error = error
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def complete(self, job: str, messages: list[dict[str, str]]) -> str:
        self.calls.append((job, messages))
        if self.error is not None:
            raise self.error
        return self.answer


ANSWER_KEY = '{"text": "1. Я йду до школи. → Idę do szkoły."}'


def _coach_setup(
    config: Any,
    *,
    last_active: str | None = None,
) -> tuple[Any, int, int]:
    """Initialise the DB and give Ania one open talk about a flashcards material."""
    init_database(config)
    conn = connect(config.storage.db_path)
    try:
        repo = MaterialsRepository(conn)
        learner = ensure_learner(conn, slug="ania", display_name="Ania")
        material = repo.create(
            mode="flashcards",
            group_slug="ania-piotr",
            content_json='{"text": "1. Я йду до школи.\\n🇵🇱 Idę do szkoły."}',
            answer_key_json=ANSWER_KEY,
            now_iso="2026-12-10T09:00:00+00:00",
        )
        talk = repo.open_talk(
            learner_id=learner.id,
            material_id=material.id,
            now_iso=last_active or datetime.now(tz=UTC).isoformat(),
        )
    finally:
        conn.close()
    return config.learners["ania"], material.id, talk.id


def _message_rows(config: Any) -> list[sqlite3.Row]:
    """Return the messages log, oldest first."""
    conn = connect(config.storage.db_path)
    try:
        return conn.execute(
            "SELECT direction, text, talk_id FROM messages ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


def _out_row_id(config: Any) -> int:
    """Return the newest outgoing message row's id."""
    conn = connect(config.storage.db_path)
    try:
        row = conn.execute(
            "SELECT id FROM messages WHERE direction = 'out' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    return int(row["id"])


def _telegram_id_of_row(config: Any, row_id: int) -> int | None:
    """Return the telegram_message_id stored on one messages row, or None."""
    conn = connect(config.storage.db_path)
    try:
        row = conn.execute(
            "SELECT telegram_message_id FROM messages WHERE id = ?", (row_id,)
        ).fetchone()
    finally:
        conn.close()
    return row["telegram_message_id"] if row is not None else None


def _talk_for_telegram_message(config: Any, chat_id: int, telegram_message_id: int) -> int | None:
    """Look up the talk behind a bot message through the public helper."""
    conn = connect(config.storage.db_path)
    try:
        return talk_id_for_message(conn, chat_id, telegram_message_id)
    finally:
        conn.close()


def _talk_row(config: Any, talk_id: int) -> sqlite3.Row:
    """Return one talks row."""
    conn = connect(config.storage.db_path)
    try:
        return conn.execute("SELECT * FROM talks WHERE id = ?", (talk_id,)).fetchone()
    finally:
        conn.close()


def test_handle_dm_answers_through_the_coach_and_stores_both_turns(configured_config):
    learner, material_id, talk_id = _coach_setup(configured_config)
    llm = FakeCoachLlm("Prawie dobrze — Idę do sklepu.")

    answer = handlers.handle_dm(configured_config, learner, 111111, "Ja idę do sklep.", llm=llm)

    assert isinstance(answer, coaching.CoachAnswer)
    assert answer.text == "Prawie dobrze — Idę do sklepu."
    assert answer.talk_id == talk_id
    job, messages = llm.calls[0]
    assert job == "coach"
    assert messages[0]["role"] == "system" and "Ukrainian" in messages[0]["content"]
    assert any("Ukrainian → Polish" in message["content"] for message in messages)
    assert messages[-1] == {"role": "user", "content": "Ja idę do sklep."}
    rows = _message_rows(configured_config)
    assert [(row["direction"], row["text"]) for row in rows] == [
        ("in", "Ja idę do sklep."),
        ("out", answer.text),
    ]
    assert all(row["talk_id"] == talk_id for row in rows)
    assert answer.message_row_id == _out_row_id(configured_config)


def test_handle_dm_feeds_the_talk_history_back_to_the_coach(configured_config):
    """Multi-turn: the second answer sees the first question and the coach's reply."""
    learner, _, _ = _coach_setup(configured_config)
    llm = FakeCoachLlm()

    handlers.handle_dm(configured_config, learner, 111111, "pierwsza wiadomość", llm=llm)
    handlers.handle_dm(configured_config, learner, 111111, "druga wiadomość", llm=llm)

    contents = [message["content"] for message in llm.calls[1][1]]
    assert "pierwsza wiadomość" in contents
    assert llm.answer in contents
    assert llm.calls[1][1][-1] == {"role": "user", "content": "druga wiadomość"}


def test_handle_dm_without_an_open_talk_starts_a_free_chat(configured_config):
    """No open talk and no previous material: the DM opens a material-less talk."""
    init_database(configured_config)
    learner = configured_config.learners["ania"]
    llm = FakeCoachLlm("Cześć! O czym chcesz porozmawiać?")

    answer = handlers.handle_dm(configured_config, learner, 111111, "Cześć", llm=llm)

    assert isinstance(answer, coaching.CoachAnswer)
    assert answer.text == "Cześć! O czym chcesz porozmawiać?"
    talks = _talks(configured_config)
    assert len(talks) == 1
    assert talks[0]["material_id"] is None and talks[0]["closed_at"] is None
    job, messages = llm.calls[0]
    assert job == "coach"
    assert messages[0]["role"] == "system" and "Ukrainian" in messages[0]["content"]
    assert not any("Ukrainian → Polish" in message["content"] for message in messages)
    assert messages[-1] == {"role": "user", "content": "Cześć"}
    rows = _message_rows(configured_config)
    assert [(row["direction"], row["text"]) for row in rows] == [
        ("in", "Cześć"),
        ("out", answer.text),
    ]
    assert all(row["talk_id"] == talks[0]["id"] for row in rows)
    assert answer.talk_id == talks[0]["id"]
    assert _streak_rows(configured_config) == []


def test_free_chat_feeds_its_history_back_to_the_coach(configured_config):
    init_database(configured_config)
    learner = configured_config.learners["ania"]
    llm = FakeCoachLlm()

    handlers.handle_dm(configured_config, learner, 111111, "pierwsza wiadomość", llm=llm)
    handlers.handle_dm(configured_config, learner, 111111, "druga wiadomość", llm=llm)

    contents = [message["content"] for message in llm.calls[1][1]]
    assert "pierwsza wiadomość" in contents
    assert llm.answer in contents
    assert len(_talks(configured_config)) == 1
    assert _streak_rows(configured_config) == []


def test_handle_dm_closes_an_idle_free_chat_and_reopens_it_lazily(configured_config):
    init_database(configured_config)
    stale = (datetime.now(tz=UTC) - timedelta(minutes=90)).isoformat()
    conn = connect(configured_config.storage.db_path)
    try:
        repo = MaterialsRepository(conn)
        row = ensure_learner(conn, slug="ania", display_name="Ania")
        talk = repo.open_free_talk(learner_id=row.id, now_iso=stale)
    finally:
        conn.close()
    learner = configured_config.learners["ania"]
    llm = FakeCoachLlm()

    answer = handlers.handle_dm(configured_config, learner, 111111, "Jesteś tam?", llm=llm)

    assert answer.text == llm.answer
    talks = _talks(configured_config)
    assert [row["id"] for row in talks] == [talk.id]
    assert talks[0]["material_id"] is None and talks[0]["closed_at"] is None
    assert [row["text"] for row in _message_rows(configured_config)] == [
        "Jesteś tam?",
        answer.text,
    ]
    assert _streak_rows(configured_config) == []


def _pending_text(config: Any, slug: str = "ania") -> str | None:
    """Return the learner's waiting DM text from the runtime config table, or None."""
    conn = connect(config.storage.db_path)
    try:
        row = conn.execute(
            "SELECT value FROM config WHERE key = ?",
            (f"{PENDING_DM_KEY_PREFIX}{slug}",),
        ).fetchone()
    finally:
        conn.close()
    return row["value"] if row is not None else None


def _close_talk(config: Any, talk_id: int) -> None:
    """Close one talk as if the learner had left it."""
    conn = connect(config.storage.db_path)
    try:
        MaterialsRepository(conn).close_talk(
            talk_id, now_iso=datetime.now(tz=UTC).isoformat()
        )
    finally:
        conn.close()


def test_handle_dm_closes_an_idle_talk_lazily_and_keeps_the_dm(configured_config):
    """Nothing runs at the mark; the next message closes it and asks where to answer."""
    stale = (datetime.now(tz=UTC) - timedelta(minutes=90)).isoformat()
    learner, material_id, talk_id = _coach_setup(configured_config, last_active=stale)
    llm = FakeCoachLlm()

    answer = handlers.handle_dm(configured_config, learner, 111111, "Jesteś tam?", llm=llm)

    assert answer == coaching.AskOnReturn(
        text=ask_on_return("uk"), material_id=material_id, mode="flashcards"
    )
    assert _talk_row(configured_config, talk_id)["closed_at"] is not None
    assert all(row["material_id"] is not None for row in _talks(configured_config))
    assert _pending_text(configured_config) == "Jesteś tam?"
    assert llm.calls == []


def test_handle_dm_with_a_previous_material_talk_keeps_the_dm_for_ask_on_return(
    configured_config,
):
    """Ask on return: a previous material talk keeps the plain DM out of free chat."""
    learner, material_id, talk_id = _coach_setup(configured_config)
    _close_talk(configured_config, talk_id)
    llm = FakeCoachLlm()

    answer = handlers.handle_dm(configured_config, learner, 111111, "Cześć", llm=llm)

    assert answer == coaching.AskOnReturn(
        text=ask_on_return("uk"), material_id=material_id, mode="flashcards"
    )
    assert llm.calls == []
    talks = _talks(configured_config)
    assert [row["material_id"] for row in talks] == [material_id]
    assert _pending_text(configured_config) == "Cześć"
    assert _message_rows(configured_config) == []


@pytest.mark.asyncio
async def test_ask_on_return_dm_replies_with_two_buttons(configured_config):
    """No open talk but a previous material talk: keep the DM and ask where to answer."""
    _, material_id, talk_id = _coach_setup(configured_config)
    _close_talk(configured_config, talk_id)
    update = make_update("Cześć", chat_id=111111, chat_type=PRIVATE)

    await handlers.coach_message(update, make_context(configured_config))

    message = update.effective_message
    assert message.replies == [ask_on_return("uk")]
    markup = message.reply_markups[0]
    buttons = [button for row in markup.inline_keyboard for button in row]
    assert [button.text for button in buttons] == [
        f"Продовжити: #{material_id} — флешкартки",
        "Поговорити з тренером",
    ]
    assert f"start=m{material_id}" in buttons[0].url
    assert buttons[1].url == "https://t.me/babciobot?start=f"
    assert _pending_text(configured_config) == "Cześć"
    assert _message_rows(configured_config) == []


@pytest.mark.asyncio
async def test_continue_button_opens_the_material_talk_and_answers_the_kept_dm(
    configured_config, monkeypatch
):
    """Tapping Продовжити reopens the latest material talk and answers the kept DM there."""
    learner, material_id, talk_id = _coach_setup(configured_config)
    _close_talk(configured_config, talk_id)
    handlers.handle_dm(
        configured_config, learner, 111111, "Co znaczy właśnie?", llm=FakeCoachLlm()
    )
    llm = FakeCoachLlm("To znaczy 'dokładnie'.")

    def fake_handle_dm(config, learner, chat_id, text, **kwargs):
        return coaching.handle_dm(config, learner, chat_id, text, llm=llm, **kwargs)

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)

    update = await _tap_work_button(configured_config, material_id)

    opened = talk_opened(
        material_id=material_id, mode="flashcards", coach_language="uk"
    )
    assert update.effective_message.replies == [opened, "To znaczy 'dokładnie'."]
    talks = _talks(configured_config)
    assert [(row["id"], row["closed_at"]) for row in talks] == [(talk_id, None)]
    assert _pending_text(configured_config) is None
    turns = _message_rows(configured_config)
    assert [(row["direction"], row["text"], row["talk_id"]) for row in turns] == [
        ("in", "Co znaczy właśnie?", talk_id),
        ("out", "To znaczy 'dokładnie'.", talk_id),
    ]
    assert llm.calls[0][1][-1] == {"role": "user", "content": "Co znaczy właśnie?"}

    repeat = await _tap_work_button(configured_config, material_id)
    assert repeat.effective_message.replies == [opened]
    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_talk_to_coach_button_opens_free_chat_and_answers_the_kept_dm(
    configured_config, monkeypatch
):
    """Tapping Поговорити з тренером opens the free chat and answers the kept DM there."""
    learner, material_id, talk_id = _coach_setup(configured_config)
    _close_talk(configured_config, talk_id)
    handlers.handle_dm(
        configured_config, learner, 111111, "Co znaczy właśnie?", llm=FakeCoachLlm()
    )
    llm = FakeCoachLlm("Pogadajmy o tym na spokojnie.")

    def fake_handle_dm(config, learner, chat_id, text, **kwargs):
        return coaching.handle_dm(config, learner, chat_id, text, llm=llm, **kwargs)

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)

    update = await _start_free(configured_config)

    assert update.effective_message.replies == [free_talk_opened("uk"), llm.answer]
    talks = _talks(configured_config)
    assert [row["material_id"] for row in talks] == [material_id, None]
    assert talks[0]["closed_at"] is not None and talks[1]["closed_at"] is None
    assert _pending_text(configured_config) is None
    turns = _message_rows(configured_config)
    assert all(row["talk_id"] == talks[1]["id"] for row in turns)
    assert [(row["direction"], row["text"]) for row in turns] == [
        ("in", "Co znaczy właśnie?"),
        ("out", llm.answer),
    ]
    assert _streak_rows(configured_config) == []
    assert not any(
        "Ukrainian → Polish" in message["content"] for message in llm.calls[0][1]
    )


def test_handle_dm_lets_the_mode_answer_without_the_llm(configured_config, monkeypatch):
    learner, _, _ = _coach_setup(configured_config)
    llm = FakeCoachLlm()

    class StubMode:
        def on_reply(self, talk: Any, material: Any, text: str) -> str:
            return "Наступна картка: Вона любить спорт."

        def coach_brief(self, material: Any) -> str:
            return ""

    monkeypatch.setattr(coaching, "mode_for", lambda name: StubMode())

    answer = handlers.handle_dm(configured_config, learner, 111111, "/dalej", llm=llm)

    assert isinstance(answer, coaching.CoachAnswer)
    assert answer.text == "Наступна картка: Вона любить спорт."
    assert llm.calls == []
    rows = _message_rows(configured_config)
    assert [row["direction"] for row in rows] == ["in", "out"]
    assert answer.message_row_id == _out_row_id(configured_config)


def test_handle_dm_survives_an_llm_failure(configured_config):
    learner, _, _ = _coach_setup(configured_config)
    llm = FakeCoachLlm(error=LlmClientError("ollama is down"))

    answer = handlers.handle_dm(configured_config, learner, 111111, "Cześć", llm=llm)

    assert answer.text == coach_failed("uk")
    assert answer.message_row_id is None
    rows = _message_rows(configured_config)
    assert [(row["direction"], row["text"]) for row in rows] == [("in", "Cześć")]


@pytest.mark.asyncio
async def test_coach_message_runs_the_sync_work_off_the_event_loop(configured_config, monkeypatch):
    """The LLM client is sync; the handler must not block long polling on it."""
    init_database(configured_config)
    seen: dict[str, int] = {}

    def fake_handle_dm(config: Any, learner: Any, chat_id: int, text: str) -> Any:
        seen["thread"] = threading.get_ident()
        return coaching.CoachAnswer("odpowiedź", talk_id=1, message_row_id=None)

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)
    main_thread = threading.get_ident()

    update = make_update("Cześć", chat_id=111111, chat_type=PRIVATE)
    await handlers.coach_message(update, make_context(configured_config))

    assert seen["thread"] != main_thread
    assert update.effective_message.replies == ["odpowiedź"]


@pytest.mark.asyncio
async def test_coach_message_renders_the_coach_markdown_as_html(configured_config, monkeypatch):
    """The model writes Markdown; Telegram must get HTML, not asterisks."""
    init_database(configured_config)

    def fake_handle_dm(config: Any, learner: Any, chat_id: int, text: str) -> Any:
        return coaching.CoachAnswer(
            "**Dobrze!** Użyj `do sklepu`.", talk_id=1, message_row_id=None
        )

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)

    update = make_update("Cześć", chat_id=111111, chat_type=PRIVATE)
    await handlers.coach_message(update, make_context(configured_config))

    message = update.effective_message
    assert message.replies == ["<b>Dobrze!</b> Użyj <code>do sklepu</code>."]
    assert message.parse_modes == ["HTML"]


@pytest.mark.asyncio
async def test_coach_message_falls_back_to_plain_text_when_telegram_rejects_html(
    configured_config, monkeypatch
):
    """A formatting bug must not cost the learner the whole answer."""
    from telegram.error import BadRequest

    init_database(configured_config)

    def fake_handle_dm(config: Any, learner: Any, chat_id: int, text: str) -> Any:
        return coaching.CoachAnswer("**Odpowiedź**", talk_id=1, message_row_id=None)

    class StrictMessage(FakeMessage):
        def __init__(self) -> None:
            super().__init__("Cześć")
            self.failed = False

        async def reply_text(self, text: str, **kwargs: Any) -> None:
            if kwargs.get("parse_mode") and not self.failed:
                self.failed = True
                raise BadRequest("can't parse entities")
            await super().reply_text(text, **kwargs)

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)
    update = make_update("Cześć", chat_id=111111, chat_type=PRIVATE)
    update.effective_message = StrictMessage()

    await handlers.coach_message(update, make_context(configured_config))

    assert update.effective_message.replies == ["**Odpowiedź**"]
    assert update.effective_message.parse_modes == [None]


# --- the daily streak fact (LAG-1209) ------------------------------------------------


def _streak_rows(config: Any) -> list[sqlite3.Row]:
    """Return the stored finished days, oldest first."""
    conn = connect(config.storage.db_path)
    try:
        return conn.execute(
            "SELECT learner_id, day FROM streak_days ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


def test_handle_dm_records_the_finished_day(configured_config):
    """A learner turn in an open material talk finishes the day exactly once."""
    learner, _, _ = _coach_setup(configured_config)
    handlers.handle_dm(configured_config, learner, 111111, "Ja idę do sklep.", llm=FakeCoachLlm())
    handlers.handle_dm(configured_config, learner, 111111, "a drugi raz", llm=FakeCoachLlm())
    rows = _streak_rows(configured_config)
    assert len(rows) == 1  # the second message of the day inserts nothing
    assert rows[0]["day"] == datetime.now(tz=UTC).date().isoformat()


def test_handle_dm_records_before_the_coach_answers(configured_config, monkeypatch, caplog):
    """A model outage must not cost the learner the day they did the work."""
    learner, _, _ = _coach_setup(configured_config)

    def locked(conn: Any, **kwargs: Any) -> bool:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("babciobot.bot.coaching.record_finished_item", locked)
    with caplog.at_level(logging.WARNING):
        answer = handlers.handle_dm(
            configured_config, learner, 111111, "Ja idę do sklep.", llm=FakeCoachLlm()
        )
    assert answer  # the reply still goes out
    assert "could not record the finished day" in caplog.text


def test_handle_dm_without_an_open_talk_records_nothing(configured_config):
    """No open talk means no finished item: free chatter on no material is not a day."""
    init_database(configured_config)  # the bot boots this way; handle_dm assumes it
    learner = configured_config.learners["ania"]
    handlers.handle_dm(
        configured_config, learner, 111111, "hej, co slychac?", llm=FakeCoachLlm()
    )
    assert _streak_rows(configured_config) == []


# --- the coach reply's Telegram id against its talk (LAG-1446) ------------------------


@pytest.mark.asyncio
async def test_coach_message_records_the_sent_telegram_id_against_the_talk(
    configured_config, monkeypatch
):
    """After reply_text succeeds, the out turn carries Telegram's id for the sent message."""
    _, _, talk_id = _coach_setup(configured_config)

    def fake_handle_dm(config, learner, chat_id, text, **kwargs):
        return coaching.handle_dm(config, learner, chat_id, text, llm=FakeCoachLlm(), **kwargs)

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)
    update = make_update("Cześć", chat_id=111111, chat_type=PRIVATE)

    await handlers.coach_message(update, make_context(configured_config))

    sent_id = update.effective_message.sent_message_ids[-1]
    out_row = _out_row_id(configured_config)
    assert _telegram_id_of_row(configured_config, out_row) == sent_id
    assert _talk_for_telegram_message(configured_config, 111111, sent_id) == talk_id


@pytest.mark.asyncio
async def test_voice_message_records_the_sent_telegram_id_against_the_talk(
    configured_config, monkeypatch
):
    """A voice reply also maps the sent Telegram message id to the talk."""
    _, _, talk_id = _coach_setup(configured_config)
    numbers = SpeechNumbers(90.0, 1, 2, 20.0)
    monkeypatch.setattr(
        handlers, "transcribe_voice", lambda config, ogg, wav: ("Opisuję obrazek.", numbers)
    )
    monkeypatch.setattr(handlers, "pronunciation_hint", lambda config, wav, language: None)

    def fake_handle_dm(config, learner, chat_id, text, **kwargs):
        return coaching.handle_dm(config, learner, chat_id, text, llm=FakeCoachLlm(), **kwargs)

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)
    update = make_voice_update(chat_id=111111, chat_type=PRIVATE)

    await handlers.voice_message(update, make_context(configured_config, bot=FakeBot()))

    sent_id = update.effective_message.sent_message_ids[-1]
    out_row = _out_row_id(configured_config)
    assert _telegram_id_of_row(configured_config, out_row) == sent_id
    assert _talk_for_telegram_message(configured_config, 111111, sent_id) == talk_id


# --- swipe-reply routing to the replied message's talk (LAG-1447) ----------------------


def _store_bot_message(
    config: Any,
    *,
    talk_id: int | None,
    telegram_message_id: int,
    chat_id: int = 111111,
    text: str = "Odpowiedź trenera.",
) -> None:
    """Append one outgoing message row carrying Telegram's id, as the handler records it."""
    conn = connect(config.storage.db_path)
    try:
        record_message(
            conn, chat_id=chat_id, direction="out", text=text,
            talk_id=talk_id, telegram_message_id=telegram_message_id,
        )
    finally:
        conn.close()


def _open_talk_on_second_material(config: Any) -> int:
    """Open Ania's talk on a second flashcards material (closing the first) and return it."""
    conn = connect(config.storage.db_path)
    try:
        repo = MaterialsRepository(conn)
        row = ensure_learner(conn, slug="ania", display_name="Ania")
        material = repo.create(
            mode="flashcards", group_slug="ania-piotr",
            content_json='{"text": "2. Я читаю книгу."}',
            answer_key_json='{"text": "2. Я читаю книгу. → Czytam książkę."}',
            now_iso="2026-12-10T10:00:00+00:00",
        )
        talk = repo.open_talk(
            learner_id=row.id, material_id=material.id,
            now_iso=datetime.now(tz=UTC).isoformat(),
        )
    finally:
        conn.close()
    return talk.id


def test_handle_dm_swipe_reply_reopens_the_replied_messages_talk(configured_config):
    """A swipe-reply to an older talked bot message moves back to that talk."""
    learner, _, talk_a = _coach_setup(configured_config)
    _store_bot_message(
        configured_config, talk_id=talk_a, telegram_message_id=7001,
        text="Wcześniejsza odpowiedź.",
    )
    talk_b = _open_talk_on_second_material(configured_config)
    llm = FakeCoachLlm("Wracamy do pierwszej kartki.")

    answer = handlers.handle_dm(
        configured_config, learner, 111111, "Dlaczego tu jest biernik?",
        llm=llm, reply_to_message_id=7001,
    )

    assert answer.talk_id == talk_a
    assert _talk_row(configured_config, talk_a)["closed_at"] is None
    assert _talk_row(configured_config, talk_b)["closed_at"] is not None
    messages = llm.calls[0][1]
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    assert "Idę do szkoły." in system and "Czytam książkę." not in system
    assert "Wcześniejsza odpowiedź." in [m["content"] for m in messages]
    rows = _message_rows(configured_config)
    assert len(rows) == 3 and all(row["talk_id"] == talk_a for row in rows)


def test_handle_dm_swipe_reply_lets_the_mode_answer_in_that_talk(configured_config, monkeypatch):
    """The mode's on_reply sees the reopened talk and its material, not the open one."""
    learner, material_a, talk_a = _coach_setup(configured_config)
    _store_bot_message(configured_config, talk_id=talk_a, telegram_message_id=7001)
    talk_b = _open_talk_on_second_material(configured_config)
    seen: dict[str, int] = {}

    class StubMode:
        def on_reply(self, talk, material, text):
            seen.update(talk=talk.id, material=material.id)
            return "Наступна картка."

        def coach_brief(self, material):
            return ""

    monkeypatch.setattr(coaching, "mode_for", lambda name: StubMode())
    answer = handlers.handle_dm(
        configured_config, learner, 111111, "/dalej",
        llm=FakeCoachLlm(), reply_to_message_id=7001,
    )

    assert seen == {"talk": talk_a, "material": material_a}
    assert answer.talk_id == talk_a
    assert _talk_row(configured_config, talk_b)["closed_at"] is not None


@pytest.mark.parametrize("with_row", [False, True])
def test_handle_dm_swipe_reply_with_no_talk_falls_back_to_the_open_talk(configured_config, with_row):
    """A reply to a handshake or hint message (no talk behind it) routes as today."""
    learner, _, talk_a = _coach_setup(configured_config)
    if with_row:
        _store_bot_message(
            configured_config, talk_id=None, telegram_message_id=7002,
            text="Cześć! Chat id: 111111",
        )

    answer = handlers.handle_dm(
        configured_config, learner, 111111, "Jeszcze pytanie",
        llm=FakeCoachLlm(), reply_to_message_id=7002,
    )

    assert answer.talk_id == talk_a


def test_handle_dm_swipe_reply_to_another_chats_message_does_not_reopen(configured_config):
    """The same Telegram id in another chat is a different message and is ignored."""
    learner, _, talk_a = _coach_setup(configured_config)
    _store_bot_message(
        configured_config, talk_id=talk_a, telegram_message_id=7010, chat_id=222222
    )
    talk_b = _open_talk_on_second_material(configured_config)

    answer = handlers.handle_dm(
        configured_config, learner, 111111, "Cześć",
        llm=FakeCoachLlm(), reply_to_message_id=7010,
    )

    assert answer.talk_id == talk_b
    assert _talk_row(configured_config, talk_a)["closed_at"] is not None


def _fake_handle_dm(config, learner, chat_id, text, **kwargs):
    """Swap the real coach reply for a fake LLM inside handle_dm."""
    return coaching.handle_dm(config, learner, chat_id, text, llm=FakeCoachLlm(), **kwargs)


@pytest.mark.asyncio
async def test_coach_message_swipe_reply_answers_in_the_replied_talk(configured_config, monkeypatch):
    """The text handler passes the replied-to bot message's id down to handle_dm."""
    _, _, talk_a = _coach_setup(configured_config)
    _store_bot_message(configured_config, talk_id=talk_a, telegram_message_id=7001)
    talk_b = _open_talk_on_second_material(configured_config)
    monkeypatch.setattr(handlers, "handle_dm", _fake_handle_dm)
    update = make_update(
        "Wracam do tego", chat_id=111111, chat_type=PRIVATE,
        reply_to_bot=True, reply_to_message_id=7001,
    )

    await handlers.coach_message(update, make_context(configured_config))

    rows = _message_rows(configured_config)
    assert rows and all(row["talk_id"] == talk_a for row in rows)
    assert _talk_row(configured_config, talk_a)["closed_at"] is None
    assert _talk_row(configured_config, talk_b)["closed_at"] is not None
    assert update.effective_message.replies == [FakeCoachLlm().answer]


@pytest.mark.asyncio
async def test_voice_message_swipe_reply_answers_in_the_replied_talk(configured_config, monkeypatch):
    """The voice handler also routes a swipe-reply to the replied bot message's talk."""
    _, _, talk_a = _coach_setup(configured_config)
    _store_bot_message(configured_config, talk_id=talk_a, telegram_message_id=7001)
    talk_b = _open_talk_on_second_material(configured_config)
    numbers = SpeechNumbers(90.0, 1, 2, 20.0)
    monkeypatch.setattr(
        handlers, "transcribe_voice", lambda config, ogg, wav: ("Opisuję obrazek.", numbers)
    )
    monkeypatch.setattr(handlers, "pronunciation_hint", lambda config, wav, language: None)
    monkeypatch.setattr(handlers, "handle_dm", _fake_handle_dm)
    update = make_voice_update(
        chat_id=111111, chat_type=PRIVATE, reply_to_bot=True, reply_to_message_id=7001
    )

    await handlers.voice_message(update, make_context(configured_config, bot=FakeBot()))

    rows = _message_rows(configured_config)
    assert rows and all(row["talk_id"] == talk_a for row in rows)
    assert _talk_row(configured_config, talk_b)["closed_at"] is not None
    assert update.effective_message.replies == [FakeCoachLlm().answer]


@pytest.mark.asyncio
async def test_group_swipe_reply_to_a_bot_message_keeps_the_echo(configured_config, monkeypatch):
    """A group reply falls back to today's echo; it never touches a coaching talk."""
    _, _, talk_a = _coach_setup(configured_config)
    _store_bot_message(configured_config, talk_id=talk_a, telegram_message_id=7001)

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a group reply must not enter the coaching loop")

    monkeypatch.setattr(handlers, "handle_dm", fail)
    update = make_update(
        "a co z tym?", chat_id=-1001234567890, chat_type=SUPERGROUP,
        reply_to_bot=True, reply_to_message_id=7001,
    )

    await handlers.coach_message(update, make_context(configured_config))

    replies = update.effective_message.replies
    assert replies and "Echo: a co z tym?" in replies[0]
