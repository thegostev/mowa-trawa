"""The private-chat coaching loop: one learner message in, one answer out (LAG-1170).

A DM reaches the learner's one open talk (ADR 0003). The talk is closed lazily when it has
gone quiet, the mode gets the first chance to answer without a model, and otherwise the
coach answers with the persona plus the material's brief plus that talk's turns (ADR 0002).
A DM with no open talk and no previous material talk opens or reopens a free chat
(``material_id`` NULL): same persona and turns, no material brief, no streak day.
Everything here is synchronous; the handler runs it with :func:`asyncio.to_thread` so
long polling never waits on the model.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from babciobot.coach.exam import days_left
from babciobot.coach.messages import ask_on_return, coach_failed, no_open_talk
from babciobot.coach.reply import reply as coach_reply
from babciobot.coach.talk import is_idle
from babciobot.config import Config, LearnerConfig
from babciobot.db.learners import ensure_learner, get_learner
from babciobot.db.messages import recent_turns, record_message, talk_id_for_message
from babciobot.db.pending import save_pending_dm, take_pending_dm
from babciobot.db.schema import connect
from babciobot.llm import LLMClient, LlmClientError
from babciobot.materials import Material, MaterialsRepository, Talk
from babciobot.modes import get_mode  # importing the package registers the shipped modes
from babciobot.modes.base import Mode, UnknownModeError
from babciobot.speech.models import SpeechNumbers
from babciobot.streaks import record_finished_item

log = logging.getLogger(__name__)

#: How many earlier messages of the talk the coach sees.
MAX_TURNS = 20


@dataclass(frozen=True)
class AskOnReturn:
    """A plain DM kept until the learner picks a talk for it (ADR 0003)."""

    text: str
    material_id: int
    mode: str


@dataclass(frozen=True)
class CoachAnswer:
    """One DM answer to send, with the talk and stored out row behind it.

    ``message_row_id`` is None for a line that was not stored as an out turn (the
    coach-failed apology); the handler then records no Telegram id.
    """

    text: str
    talk_id: int
    message_row_id: int | None


def mode_for(mode_name: str) -> Mode | None:
    """Return the registered mode behind a stored material, or None if it was removed."""
    try:
        return get_mode(mode_name)
    except UnknownModeError:
        log.warning(
            "material uses an unregistered mode %r; the coach answers without a brief",
            mode_name,
        )
        return None


def _store_turn(
    conn: sqlite3.Connection,
    *,
    talk_id: int,
    learner_id: int,
    chat_id: int,
    direction: str,
    text: str,
    now_iso: str,
) -> int:
    """Append one turn to the messages log and return its row id."""
    return record_message(
        conn,
        chat_id=chat_id,
        direction=direction,
        text=text,
        talk_id=talk_id,
        learner_id=learner_id,
        now_iso=now_iso,
    )


def _voice_brief(voice: SpeechNumbers) -> str:
    """Return the system line that gives the coach the voice facts and no score."""
    return (
        "The learner sent a voice answer. Speech numbers (facts, not a score): "
        f"{voice.coach_note()}. Give feedback on content, pace and fluency; "
        "do not score pronunciation."
    )


def take_pending_dm_text(config: Config, learner: LearnerConfig) -> str | None:
    """Take the learner's waiting ask-on-return DM and return its text, or None."""
    conn = connect(config.storage.db_path)
    try:
        pending = take_pending_dm(conn, learner.key)
    finally:
        conn.close()
    return pending.text if pending is not None else None


def open_material_talk_for(config: Config, learner: LearnerConfig) -> Talk | None:
    """Return the learner's open, non-idle talk about a material, or None.

    An idle talk closes here like on a plain DM (ADR 0003); a free talk, closed talk or
    missing learner row has nothing to forward to. Sync: run via ``asyncio.to_thread``.
    """
    now = datetime.now(tz=UTC)
    now_iso = now.isoformat()
    conn = connect(config.storage.db_path)
    try:
        stored = get_learner(conn, learner.key)
        if stored is None:
            return None
        repo = MaterialsRepository(conn)
        talk = repo.open_talk_for(stored.id)
        if talk is None:
            return None
        if is_idle(talk, now=now, idle_minutes=config.coach.talk_idle_minutes):
            repo.close_talk(talk.id, now_iso=now_iso)
            log.info("talk_id=%s closed lazily after %s idle minutes", talk.id,
                     config.coach.talk_idle_minutes)
            return None
        return talk if talk.material_id is not None else None
    finally:
        conn.close()


def close_open_talk(config: Config, learner: LearnerConfig) -> bool:
    """Close the learner's open talk now and return True when one was closed.

    Synchronous on purpose: the handler runs it with :func:`asyncio.to_thread` so a locked
    database never stalls long polling.
    """
    now_iso = datetime.now(tz=UTC).isoformat()
    conn = connect(config.storage.db_path)
    try:
        stored = get_learner(conn, learner.key)
        if stored is None:
            return False
        repo = MaterialsRepository(conn)
        talk = repo.open_talk_for(stored.id)
        if talk is None:
            return False
        closed = repo.close_talk(talk.id, now_iso=now_iso)
        if closed:
            log.info("talk_id=%s closed by /koniec learner=%s", talk.id, learner.key)
        return closed
    finally:
        conn.close()


def _record_finished_day(
    conn: sqlite3.Connection, *, learner_id: int, moment: datetime
) -> None:
    """Store today's finished item for the streak; never fail the turn over it.

    A streak is a nice number, and the learner's answer matters more: a database problem
    here is logged and the reply still goes out.
    """
    try:
        record_finished_item(conn, learner_id=learner_id, moment=moment)
    except sqlite3.Error as exc:
        log.warning(
            "could not record the finished day learner_id=%s: %s: %s",
            learner_id,
            type(exc).__name__,
            exc,
        )


def _reopen_replied_talk(
    conn: sqlite3.Connection,
    repo: MaterialsRepository,
    *,
    learner_id: int,
    chat_id: int,
    reply_to_message_id: int,
    now_iso: str,
) -> Talk | None:
    """Reopen the talk behind a replied-to bot message of this chat, or return None.

    The lookup is keyed on ``(chat_id, telegram_message_id)`` so a bot message from another
    chat never resolves here. A message with no talk (handshake, pronunciation hint) or a
    talk of another learner returns None and the caller falls back to its usual routing.
    """
    talk_id = talk_id_for_message(conn, chat_id, reply_to_message_id)
    if talk_id is None:
        return None
    if not repo.reopen_talk(talk_id, learner_id=learner_id, now_iso=now_iso):
        log.warning(
            "reply to message_id=%s resolved to talk_id=%s of another learner; ignored",
            reply_to_message_id,
            talk_id,
        )
        return None
    talk = repo.get_talk(talk_id)
    if talk is None:
        log.error(
            "reply to message_id=%s resolved to missing talk_id=%s",
            reply_to_message_id,
            talk_id,
        )
        return None
    log.info(
        "talk_id=%s reopened by reply to message_id=%s chat_id=%s",
        talk.id,
        reply_to_message_id,
        chat_id,
    )
    return talk


def handle_dm(
    config: Config,
    learner: LearnerConfig,
    chat_id: int,
    text: str,
    *,
    llm: LLMClient | None = None,
    voice: SpeechNumbers | None = None,
    reply_to_message_id: int | None = None,
) -> CoachAnswer | AskOnReturn:
    """Answer one DM in the learner's open coaching talk and return the reply.

    Order (ADR 0002): a swipe-reply to a bot message of this chat reopens that message's
    talk; otherwise the open talk is found (or lazily closed when idle). The mode gets the
    first chance to answer without a model, and otherwise the coach answers. Every turn is
    written to ``messages``; the LLM client writes ``llm_calls`` itself. A DM with no open
    talk but a previous material talk is kept as a pending DM and returns
    :class:`AskOnReturn` instead of an answer (ADR 0003). A coach answer returns
    :class:`CoachAnswer` with the talk id and the stored out turn's row id, so the handler
    can record the sent Telegram id on it.

    Args:
        config: Loaded config.
        learner: The DM's learner, resolved from the chat id.
        chat_id: The private chat id.
        text: The learner's message (the transcript, for a voice answer).
        llm: Inject an LLM client (tests); otherwise one is built and closed here.
        voice: Speech numbers when the message arrived as a voice note; None for text.
        reply_to_message_id: Telegram id of the bot message this DM replies to, when the
            swipe-reply names one of this bot's own messages; None for a plain DM.
    """
    now = datetime.now(tz=UTC)
    now_iso = now.isoformat()
    conn = connect(config.storage.db_path)
    try:
        repo = MaterialsRepository(conn)
        stored_learner = ensure_learner(
            conn,
            slug=learner.key,
            display_name=learner.display_name,
            now_iso=now_iso,
        )
        talk: Talk | None = None
        if reply_to_message_id is not None:
            talk = _reopen_replied_talk(
                conn,
                repo,
                learner_id=stored_learner.id,
                chat_id=chat_id,
                reply_to_message_id=reply_to_message_id,
                now_iso=now_iso,
            )
        if talk is None:
            talk = repo.open_talk_for(stored_learner.id)
            if talk is not None and is_idle(
                talk, now=now, idle_minutes=config.coach.talk_idle_minutes
            ):
                repo.close_talk(talk.id, now_iso=now_iso)
                log.info(
                    "talk_id=%s closed lazily after %s idle minutes",
                    talk.id,
                    config.coach.talk_idle_minutes,
                )
                talk = None
        if talk is None:
            latest = repo.latest_material_talk(stored_learner.id)
            if latest is not None:
                material_for_button = (
                    repo.get(latest.material_id)
                    if latest.material_id is not None
                    else None
                )
                if material_for_button is None:
                    log.error(
                        "latest material talk_id=%s points at missing material_id=%s",
                        latest.id,
                        latest.material_id,
                    )
                    return CoachAnswer(
                        no_open_talk(learner.coach_language), latest.id, None
                    )
                save_pending_dm(
                    conn,
                    learner_slug=learner.key,
                    text=text,
                    now_iso=now_iso,
                )
                log.info(
                    "ask on return chat_id=%s learner=%s material_id=%s",
                    chat_id,
                    learner.key,
                    material_for_button.id,
                )
                return AskOnReturn(
                    text=ask_on_return(learner.coach_language),
                    material_id=material_for_button.id,
                    mode=material_for_button.mode,
                )
            talk = repo.open_free_talk(learner_id=stored_learner.id, now_iso=now_iso)
            log.info(
                "dm opened free talk_id=%s chat_id=%s learner=%s",
                talk.id,
                chat_id,
                learner.key,
            )

        material: Material | None = None
        if talk.material_id is not None:
            material = repo.get(talk.material_id)
            if material is None:  # the talks FK makes this impossible; log it if it happens
                log.error(
                    "talk_id=%s points at missing material_id=%s", talk.id, talk.material_id
                )
                return CoachAnswer(no_open_talk(learner.coach_language), talk.id, None)
        repo.touch_talk(talk.id, now_iso=now_iso)
        if material is not None:
            # The learner wrote in an open talk about a material, so her item for the day is
            # finished (LAG-1209) — a drill, or any talk turn on the material. It is recorded
            # before the answer: a model outage must not cost her the day she did the work.
            # The table takes one row per UTC day, so this is a no-op after the first
            # message. A free chat has no material, so it records no streak day.
            _record_finished_day(conn, learner_id=stored_learner.id, moment=now)

        mode = mode_for(material.mode) if material is not None else None
        if material is not None and mode is not None:
            direct = mode.on_reply(talk, material, text)
            if direct is not None:
                _store_turn(
                    conn,
                    talk_id=talk.id,
                    learner_id=stored_learner.id,
                    chat_id=chat_id,
                    direction="in",
                    text=text,
                    now_iso=now_iso,
                )
                out_row_id = _store_turn(
                    conn,
                    talk_id=talk.id,
                    learner_id=stored_learner.id,
                    chat_id=chat_id,
                    direction="out",
                    text=direct,
                    now_iso=now_iso,
                )
                log.info("talk_id=%s answered by mode=%s", talk.id, material.mode)
                return CoachAnswer(direct, talk.id, out_row_id)

        turns = recent_turns(conn, talk.id, limit=MAX_TURNS)
        brief: str | None = (
            mode.coach_brief(material) if mode is not None and material is not None else None
        )
        if voice is not None:
            note = _voice_brief(voice)
            brief = f"{brief}\n\n{note}" if brief else note
        _store_turn(
            conn,
            talk_id=talk.id,
            learner_id=stored_learner.id,
            chat_id=chat_id,
            direction="in",
            text=text,
            now_iso=now_iso,
        )
        client = llm if llm is not None else LLMClient(config)
        try:
            answer = coach_reply(
                client,
                coach_language=learner.coach_language,
                exam_days=days_left(now, config.exam.date),
                brief=brief,
                turns=turns,
                text=text,
            )
        except LlmClientError as exc:
            log.warning(
                "coach reply failed chat_id=%s talk_id=%s: %s: %s",
                chat_id,
                talk.id,
                type(exc).__name__,
                exc,
            )
            return CoachAnswer(coach_failed(learner.coach_language), talk.id, None)
        finally:
            if llm is None:
                client.close()
        out_row_id = _store_turn(
            conn,
            talk_id=talk.id,
            learner_id=stored_learner.id,
            chat_id=chat_id,
            direction="out",
            text=answer,
            now_iso=now_iso,
        )
        log.info("talk_id=%s answered by the coach (turns=%d)", talk.id, len(turns) + 1)
        return CoachAnswer(answer, talk.id, out_row_id)
    finally:
        conn.close()
