"""Telegram handlers — thin async callbacks over pure decision functions.

Two things shape everything here.

**Privacy mode is ON** (`can_read_all_group_messages: false`, decided in T-03). In the
shared group Telegram only delivers commands, replies to the bot's own messages, and
messages that @-mention it; ordinary chatter between Ania and Piotr never reaches the bot.
That is deliberate — drills happen in DMs, the group is for commands and announcements. The
echo handler re-checks "was this addressed to me?" in code anyway instead of trusting the
platform setting: if privacy mode is ever switched off by accident, the bot must not start
echoing every group message. Silence in the group is the correct default, not a bug.

**Chat ids are unset until T-03/FYR-180 captures them.** With no ids configured the bot
runs in bootstrap mode and answers anywhere, so Ania can read the chat id off ``/status``
and paste it into ``config.toml``. As soon as one id is configured the allowlist is live
and unknown chats are ignored silently (logged, never answered — an unknown chat is either
a stranger or a mistake, and replying to it teaches a stranger the bot exists).
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from babciobot.bot import zart
from babciobot.bot.coaching import (
    AskOnReturn,
    CoachAnswer,
    close_open_talk,
    handle_dm,
    mode_for,
    open_material_talk_for,
    take_pending_dm_text,
)
from babciobot.bot.status import collect_status
from babciobot.coach.messages import (
    ask_for_reason,
    coach_failed,
    continue_talk_button,
    free_talk_button,
    free_talk_opened,
    help_text,
    no_open_talk,
    nothing_to_close,
    pronunciation_coach,
    talk_closed,
    talk_opened,
    thank_you,
    unknown_material,
    voice_busy,
    voice_too_long,
    voice_unclear,
)
from babciobot.coach.persona import DEFAULT_COACH_LANGUAGE
from babciobot.config import Config, LearnerConfig
from babciobot.db.error_reports import record_error_report
from babciobot.db.messages import set_telegram_message_id
from babciobot.db.schema import connect
from babciobot.delivery.markdown import PARSE_MODE, markdown_to_html
from babciobot.llm import LLMClient
from babciobot.materials.opening import (
    OpenedFreeTalk,
    OpenedTalk,
    open_free_talk,
    open_material_talk,
)
from babciobot.speech import (
    AudioTooLong,
    SpeechNumbers,
    check_length,
    duration_seconds,
    make_transcriber,
    pronunciation_hint,
    speech_numbers,
    to_wav,
)
from babciobot.speech.transcriber import TranscriberBusy

log = logging.getLogger(__name__)

# Keys under ``Application.bot_data`` — the handlers' only shared state.
CONFIG_KEY = "config"
STARTED_AT_KEY = "started_at"

# The group is not where drills happen; every group reply says so once.
_GROUP_NUDGE = "Ćwiczenia robimy na priv — napisz do mnie w DM."

# The Work button's deep link payload: ``?start=m<material_id>`` (delivery builds it).
_START_MATERIAL = re.compile(r"^m(\d+)$")

# The free chat's deep link payload: ``?start=f`` (the ask-on-return button and /start f).
_START_FREE = "f"


def is_bootstrap_mode(config: Config) -> bool:
    """Return True when no chat id is configured yet, so the bot answers anywhere."""
    return not config.chats.allowed_ids()


def chat_allowed(config: Config, chat_id: int) -> bool:
    """Return True if this chat may be served.

    Args:
        config: Loaded config holding the ``[chats]`` allowlist.
        chat_id: The Telegram chat id the update came from.
    """
    allowed = config.chats.allowed_ids()
    if not allowed:
        return True  # bootstrap: no ids known yet, see module docstring
    return chat_id in allowed


@lru_cache(maxsize=8)
def _mention_pattern(bot_username: str) -> re.Pattern[str]:
    """Compile a word-boundary matcher for ``@bot_username``.

    A plain substring test says ``@babciobot2`` and ``@babciobotics`` are addressing
    ``@babciobot``, which in the shared group means the bot answers messages meant for a
    different bot. Telegram usernames are ``[A-Za-z0-9_]``, so the mention ends where a
    character outside that class does; the lookbehind stops ``@@babciobot`` and
    ``@not_babciobot`` from counting too.

    Args:
        bot_username: Bot username without the leading ``@``.
    """
    return re.compile(rf"(?<![\w@])@{re.escape(bot_username)}(?!\w)", re.IGNORECASE)


def strip_bot_mention(text: str, bot_username: str) -> str:
    """Remove ``@bot_username`` mentions from a message body, collapsing whitespace.

    Args:
        text: Raw message text.
        bot_username: Bot username without the leading ``@``.
    """
    mention = f"@{bot_username}".lower()
    kept = [word for word in text.split() if word.lower().strip(",:") != mention]
    return " ".join(kept).strip()


def is_addressed_to_bot(
    text: str,
    bot_username: str,
    *,
    reply_to_bot: bool = False,
) -> bool:
    """Return True if a group message was addressed to the bot.

    Under privacy mode Telegram only delivers such messages anyway; checking again in code
    keeps the behaviour correct if privacy mode is ever turned off.

    Args:
        text: Raw message text.
        bot_username: Bot username without the leading ``@``.
        reply_to_bot: True if the message is a reply to one of the bot's own messages.
    """
    if reply_to_bot:
        return True
    return _mention_pattern(bot_username).search(text) is not None


def compose_echo(
    text: str,
    *,
    chat_type: str,
    bot_username: str,
    reply_to_bot: bool = False,
) -> str | None:
    """Build the echo reply for a text message, or None to stay silent.

    Echo is the FYR-183 placeholder for the drill loop (T-07 replaces the body, not the
    routing). In a DM everything is echoed; in the group only messages addressed to the bot
    are, and the reply points back to the DM.

    Args:
        text: Raw message text.
        chat_type: Telegram chat type (``private``, ``group``, ``supergroup``, ``channel``).
        bot_username: Bot username without the leading ``@``.
        reply_to_bot: True if the message replies to one of the bot's own messages.

    Returns:
        The reply text, or None when the bot should not answer at all.
    """
    body = text.strip()
    if chat_type == ChatType.PRIVATE:
        if not body:
            return None
        return f"Echo: {body}"

    if not is_addressed_to_bot(body, bot_username, reply_to_bot=reply_to_bot):
        return None  # group chatter the bot was not addressed in — stay quiet
    stripped = strip_bot_mention(body, bot_username)
    if not stripped:
        return f"Jestem tutaj. {_GROUP_NUDGE}"
    return f"Echo: {stripped}\n({_GROUP_NUDGE})"


def _config_of(context: ContextTypes.DEFAULT_TYPE) -> Config:
    """Return the Config stashed in ``bot_data`` when the application was built."""
    return context.application.bot_data[CONFIG_KEY]


def _started_at(context: ContextTypes.DEFAULT_TYPE) -> datetime:
    """Return the process start time stashed in ``bot_data``."""
    return context.application.bot_data.get(
        STARTED_AT_KEY, datetime.now(tz=UTC)
    )


def _gate(update: Update, config: Config) -> tuple[int, str] | None:
    """Return ``(chat_id, chat_type)`` if this update may be served, else None.

    Unknown chats are logged at warning level and dropped without a reply.
    """
    chat = update.effective_chat
    if chat is None:  # e.g. a poll answer — nothing to reply to
        return None
    if not chat_allowed(config, chat.id):
        log.warning(
            "ignoring update from unconfigured chat id=%s type=%s title=%r",
            chat.id,
            chat.type,
            getattr(chat, "title", None),
        )
        return None
    return chat.id, str(chat.type)


def _replies_to_this_bot(update: Update, bot_username: str) -> Any:
    """Return the replied-to message when it is one of this bot's own, else None."""
    message = update.effective_message
    replied: Any = getattr(message, "reply_to_message", None)
    if replied is None:
        return None
    sender = getattr(replied, "from_user", None)
    if sender is None:
        return None
    is_this_bot = bool(getattr(sender, "is_bot", False)) and (
        (getattr(sender, "username", "") or "").lower() == bot_username.lower()
    )
    return replied if is_this_bot else None


def _reply_to_bot(update: Update, bot_username: str) -> bool:
    """Return True if the message replies to one of this bot's own messages."""
    return _replies_to_this_bot(update, bot_username) is not None


def _replied_bot_message_id(update: Update, bot_username: str) -> int | None:
    """Return Telegram's id of the bot message this one replies to, or None."""
    replied = _replies_to_this_bot(update, bot_username)
    if replied is None:
        return None
    message_id = getattr(replied, "message_id", None)
    return int(message_id) if message_id is not None else None


async def _handle_dm_off_loop(
    config: Config,
    learner: LearnerConfig,
    chat_id: int,
    text: str,
    *,
    voice: SpeechNumbers | None = None,
    reply_to_message_id: int | None = None,
) -> CoachAnswer | AskOnReturn:
    """Run :func:`handle_dm` in a worker thread, passing optional arguments when set."""
    if reply_to_message_id is None and voice is None:
        return await asyncio.to_thread(handle_dm, config, learner, chat_id, text)
    if reply_to_message_id is None:
        return await asyncio.to_thread(
            handle_dm, config, learner, chat_id, text, voice=voice
        )
    return await asyncio.to_thread(
        handle_dm,
        config,
        learner,
        chat_id,
        text,
        voice=voice,
        reply_to_message_id=reply_to_message_id,
    )


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Answer ``/status`` with the health report (T-06's "is it alive" probe)."""
    config = _config_of(context)
    gated = _gate(update, config)
    if gated is None:
        return
    chat_id, _ = gated
    # collect_status opens the SQLite file and stats it; with a locked database that
    # blocks for up to check_database's two-second timeout, and blocking here stalls
    # long polling for every chat. Off the event loop it goes.
    report = await asyncio.to_thread(collect_status, config, started_at=_started_at(context))
    log.info("status requested chat_id=%s db_ok=%s", chat_id, report.db_ok)
    message = update.effective_message
    if message is None:
        return
    await message.reply_text(report.as_text(current_chat_id=chat_id))


def parse_start_material(args: Sequence[str]) -> int | None:
    """Return the material id carried by a Work button tap, or None.

    Telegram delivers ``?start=m<material_id>`` as the first ``/start`` argument; anything
    else (a plain ``/start``, a hand-typed payload) is not a Work button tap.

    Args:
        args: ``context.args`` of the ``/start`` command.
    """
    if not args:
        return None
    match = _START_MATERIAL.match(str(args[0]).strip())
    return int(match.group(1)) if match is not None else None


def parse_start_free(args: Sequence[str]) -> bool:
    """Return True if this ``/start`` call is the free chat's ``f`` payload.

    Args:
        args: ``context.args`` of the ``/start`` command.
    """
    return bool(args) and str(args[0]).strip() == _START_FREE


def open_talk_from_start(
    config: Config, learner: LearnerConfig, material_id: int
) -> OpenedTalk | None:
    """Open or reopen the talk for one Work button tap and return it.

    Synchronous on purpose: the handler runs it with :func:`asyncio.to_thread` so a locked
    database never stalls long polling. Returns None when no material has that id; then
    nothing is written.

    Args:
        config: Loaded config holding ``storage.db_path``.
        learner: The DM's learner, resolved from the chat id.
        material_id: Id from the deep link payload.
    """
    conn = connect(config.storage.db_path)
    try:
        return open_material_talk(
            conn,
            learner_slug=learner.key,
            learner_display_name=learner.display_name,
            material_id=material_id,
        )
    finally:
        conn.close()


def open_free_talk_from_start(config: Config, learner: LearnerConfig) -> OpenedFreeTalk:
    """Open or reopen the learner's free chat for ``/start f`` and return it.

    Synchronous on purpose: the handler runs it with :func:`asyncio.to_thread` so a locked
    database never stalls long polling.

    Args:
        config: Loaded config holding ``storage.db_path``.
        learner: The DM's learner, resolved from the chat id.
    """
    conn = connect(config.storage.db_path)
    try:
        return open_free_talk(
            conn,
            learner_slug=learner.key,
            learner_display_name=learner.display_name,
        )
    finally:
        conn.close()


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Answer ``/start`` — the Work button taps into a talk, anything else is a handshake.

    ``/start m<material_id>`` is the Work button (ADR 0003): it opens or reopens the talk
    for that material with no questions asked and says in one short line what the talk is
    about. ``/start f`` opens or reopens the free chat the same way. A plain ``/start``
    still prints the chat id — the handshake that captures ids.
    """
    config = _config_of(context)
    gated = _gate(update, config)
    if gated is None:
        return
    chat_id, chat_type = gated
    learner = config.learner_for_chat(chat_id)
    who = learner.display_name if learner else "nieznany rozmówca"
    log.info("start received chat_id=%s learner=%s", chat_id, who)
    message = update.effective_message
    if message is None:
        return

    args = getattr(context, "args", None) or ()
    if parse_start_free(args) and chat_type == ChatType.PRIVATE and learner is not None:
        free_opened = await asyncio.to_thread(open_free_talk_from_start, config, learner)
        log.info("free chat opened talk_id=%s learner=%s", free_opened.talk.id, learner.key)
        await message.reply_text(free_talk_opened(learner.coach_language))
        await _answer_pending_dm(config, learner, message, chat_id=chat_id)
        return

    material_id = parse_start_material(args)
    if material_id is not None and chat_type == ChatType.PRIVATE and learner is not None:
        opened = await asyncio.to_thread(
            open_talk_from_start, config, learner, material_id
        )
        if opened is None:
            log.info(
                "work button for unknown material_id=%s chat_id=%s learner=%s",
                material_id,
                chat_id,
                learner.key,
            )
            await message.reply_text(unknown_material(learner.coach_language))
            return
        log.info(
            "work button opened talk_id=%s material_id=%s learner=%s",
            opened.talk.id,
            opened.material.id,
            learner.key,
        )
        await message.reply_text(
            talk_opened(
                material_id=opened.material.id,
                mode=opened.material.mode,
                coach_language=learner.coach_language,
            )
        )
        await _answer_pending_dm(config, learner, message, chat_id=chat_id)
        return

    await message.reply_text(
        f"Cześć! Tu Babcia (@{config.telegram.bot_username}).\n"
        f"Chat id: {chat_id}\n"
        "Na razie tylko echo i /status — materiały treningowe i rozmowy przyjdą wkrótce."
    )


async def coach_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Answer a text message: the coaching loop in a DM, the DM nudge in a group.

    A DM from a configured learner goes through :func:`handle_dm`; bot commands are
    registered separately and never reach this handler. With no chat ids configured the
    FYR-183 placeholder echo keeps working so the ids can still be captured.
    """
    config = _config_of(context)
    gated = _gate(update, config)
    if gated is None:
        return
    chat_id, chat_type = gated
    message = update.effective_message
    if message is None:
        return
    text = (getattr(message, "text", None) or "").strip()
    if not text:
        log.debug("empty message for chat_id=%s (nothing to answer)", chat_id)
        return

    learner = config.learner_for_chat(chat_id) if chat_type == ChatType.PRIVATE else None
    if learner is None:
        echo = compose_echo(
            text,
            chat_type=chat_type,
            bot_username=config.telegram.bot_username,
            reply_to_bot=_reply_to_bot(update, config.telegram.bot_username),
        )
        if echo is None:
            log.debug(
                "no reply for chat_id=%s type=%s (not addressed)", chat_id, chat_type
            )
            return
        log.info("reply chat_id=%s type=%s chars=%d", chat_id, chat_type, len(text))
        await message.reply_text(echo)
        return
    reply = await _handle_dm_off_loop(
        config,
        learner,
        chat_id,
        text,
        reply_to_message_id=_replied_bot_message_id(update, config.telegram.bot_username),
    )
    log.info("reply chat_id=%s type=%s chars=%d", chat_id, chat_type, len(text))
    await _send_dm_reply(message, reply, config=config, learner=learner, chat_id=chat_id)


async def _answer_pending_dm(
    config: Config, learner: LearnerConfig, message: Any, *, chat_id: int
) -> None:
    """Answer the DM kept for ask-on-return in the talk just opened, if any."""
    waiting = await asyncio.to_thread(take_pending_dm_text, config, learner)
    if waiting is None:
        return
    reply = await asyncio.to_thread(handle_dm, config, learner, chat_id, waiting)
    log.info("pending dm answered chat_id=%s learner=%s", chat_id, learner.key)
    await _send_dm_reply(
        message, reply, config=config, learner=learner, chat_id=chat_id
    )


async def _send_dm_reply(
    message: Any,
    reply: CoachAnswer | AskOnReturn,
    *,
    config: Config,
    learner: LearnerConfig,
    chat_id: int,
) -> None:
    """Send one coaching reply and record the sent Telegram id on its out turn."""
    if isinstance(reply, AskOnReturn):
        await _send_coach_reply(
            message,
            reply.text,
            chat_id=chat_id,
            reply_markup=_ask_on_return_keyboard(config, learner, reply),
        )
        return
    sent = await _send_coach_reply(message, reply.text, chat_id=chat_id)
    if reply.message_row_id is not None and sent is not None:
        await asyncio.to_thread(
            record_reply_message_id, config, reply.message_row_id, sent.message_id
        )


def record_reply_message_id(
    config: Config, message_row_id: int, telegram_message_id: int
) -> None:
    """Store Telegram's id on a stored outgoing message row.

    Synchronous on purpose: the handler runs it with :func:`asyncio.to_thread` so a locked
    database never stalls long polling.
    """
    conn = connect(config.storage.db_path)
    try:
        set_telegram_message_id(conn, message_row_id, telegram_message_id)
    finally:
        conn.close()


def _start_url(bot_username: str, payload: str) -> str:
    """Return the bot DM deep link a button opens with ``/start <payload>``."""
    return f"https://t.me/{bot_username.strip()}?start={payload}"


def _ask_on_return_keyboard(
    config: Config, learner: LearnerConfig, ask: AskOnReturn
) -> InlineKeyboardMarkup:
    """Build the two ask-on-return buttons: continue the latest material or free chat."""
    language = learner.coach_language
    username = config.telegram.bot_username
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    continue_talk_button(
                        material_id=ask.material_id,
                        mode=ask.mode,
                        coach_language=language,
                    ),
                    url=_start_url(username, f"m{ask.material_id}"),
                )
            ],
            [
                InlineKeyboardButton(
                    free_talk_button(language),
                    url=_start_url(username, _START_FREE),
                )
            ],
        ]
    )


async def _send_coach_reply(
    message: Any,
    text: str,
    *,
    chat_id: int,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> Any:
    """Send the coach's Markdown as Telegram HTML, falling back to plain text if refused.

    The fallback exists because a formatting bug must never cost the learner the whole
    answer: if Telegram rejects the entities, the raw text still arrives. Returns the
    sent Telegram message so the caller can record its id.
    """
    try:
        return await message.reply_text(
            markdown_to_html(text),
            parse_mode=PARSE_MODE,
            reply_markup=reply_markup,
        )
    except BadRequest as exc:
        log.warning(
            "HTML reply rejected chat_id=%s (%s); sending plain text", chat_id, exc
        )
        return await message.reply_text(text, reply_markup=reply_markup)


def transcribe_voice(config: Config, ogg: Path, wav: Path) -> tuple[str, SpeechNumbers]:
    """Convert and transcribe one downloaded voice note. Blocking; run in a thread.

    Raises:
        AudioTooLong: if the note exceeds ``[speech] max_seconds``.
        TranscriberBusy: if Superwhisper is in use.
        TranscriptionError: if the note cannot be transcribed.
    """
    to_wav(ogg, wav)
    check_length(duration_seconds(wav), config.speech.max_seconds)
    transcript = make_transcriber(config).transcribe(wav)
    return transcript.text.strip(), speech_numbers(transcript)


async def voice_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Answer a DM voice note: transcribe it, then run the coaching loop with the text.

    The transcript becomes the learner's turn, and the factual speech numbers travel to
    the coach with the material brief. A note over the limit, a busy Superwhisper and an
    unreadable note each get one short coach-language line, never silence.
    """
    config = _config_of(context)
    gated = _gate(update, config)
    if gated is None:
        return
    chat_id, chat_type = gated
    message = update.effective_message
    voice = getattr(message, "voice", None) if message is not None else None
    if message is None or voice is None:
        return
    if chat_type != ChatType.PRIVATE:
        await message.reply_text(_GROUP_NUDGE)
        return
    learner = config.learner_for_chat(chat_id)
    if learner is None:
        log.warning("voice from unregistered DM chat_id=%s; ignored", chat_id)
        return
    language = learner.coach_language
    if voice.duration > config.speech.max_seconds:
        await message.reply_text(voice_too_long(config.speech.max_seconds, language))
        return

    temp_dir = Path(tempfile.mkdtemp(prefix="babciobot-voice-"))
    ogg, wav = temp_dir / "voice.oga", temp_dir / "voice.wav"
    try:
        try:
            telegram_file = await context.bot.get_file(voice.file_id)
            await telegram_file.download_to_drive(ogg)
            log.info(
                "voice downloaded chat_id=%s learner=%s duration=%ss",
                chat_id,
                learner.key,
                voice.duration,
            )
            transcript, numbers = await asyncio.to_thread(
                transcribe_voice, config, ogg, wav
            )
        except AudioTooLong:
            await message.reply_text(
                voice_too_long(config.speech.max_seconds, language)
            )
            return
        except TranscriberBusy:
            log.info("voice busy chat_id=%s learner=%s", chat_id, learner.key)
            await message.reply_text(voice_busy(language))
            return
        except Exception as exc:  # noqa: BLE001 - the learner always gets one line
            log.warning(
                "voice transcription failed chat_id=%s learner=%s: %s: %s",
                chat_id,
                learner.key,
                type(exc).__name__,
                exc,
            )
            await message.reply_text(voice_unclear(language))
            return

        if not transcript:
            await message.reply_text(voice_unclear(language))
            return
        log.info(
            "voice transcribed chat_id=%s learner=%s chars=%d",
            chat_id,
            learner.key,
            len(transcript),
        )
        # Start the hint while the coach composes; the WAV lives until the outer finally.
        hint_task = asyncio.create_task(
            asyncio.to_thread(pronunciation_hint, config, wav, language)
        )
        reply = await _handle_dm_off_loop(
            config,
            learner,
            chat_id,
            transcript,
            voice=numbers,
            reply_to_message_id=_replied_bot_message_id(
                update, config.telegram.bot_username
            ),
        )
        await _send_dm_reply(
            message, reply, config=config, learner=learner, chat_id=chat_id
        )
        hint = await hint_task
        if hint and not isinstance(reply, AskOnReturn):
            # A separate message on purpose: the hint is not the coach's answer. It goes
            # through the same Markdown -> Telegram HTML path, with the same fallback.
            await _send_coach_reply(
                message, pronunciation_coach(hint, language), chat_id=chat_id
            )
            log.info("pronunciation hint sent chat_id=%s chars=%d", chat_id, len(hint))
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def record_report(config: Config, learner_slug: str, reason: str) -> int:
    """Store one flagged set row on its own short-lived connection and return its id.

    Synchronous on purpose: the handler runs it with :func:`asyncio.to_thread` so a locked
    database never stalls long polling.
    """
    conn = connect(config.storage.db_path)
    try:
        report = record_error_report(conn, learner_slug=learner_slug, reason=reason)
    finally:
        conn.close()
    return report.id


async def zglos_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle ``/zglos <reason>``: store the report in the flagged set, DM only.

    Usable any time, in a talk or not (PRD 0001 decision 8). No LLM call: the learner gets
    one short thank-you in her coach language. With no reason, the bot asks for one and
    stores nothing.
    """
    config = _config_of(context)
    gated = _gate(update, config)
    if gated is None:
        return
    chat_id, chat_type = gated
    message = update.effective_message
    if message is None:
        return
    if chat_type != ChatType.PRIVATE:
        await message.reply_text(_GROUP_NUDGE)
        return

    learner = config.learner_for_chat(chat_id)
    language = learner.coach_language if learner else DEFAULT_COACH_LANGUAGE
    args = getattr(context, "args", None) or ()
    reason = " ".join(str(part) for part in args).strip()
    if not reason:
        log.info("zglos without a reason chat_id=%s", chat_id)
        await message.reply_text(ask_for_reason(language))
        return

    if learner is None:
        log.warning("zglos from an unregistered DM chat_id=%s; storing as 'unknown'", chat_id)
    learner_slug = learner.key if learner else "unknown"
    report_id = await asyncio.to_thread(record_report, config, learner_slug, reason)
    log.info(
        "zglos stored chat_id=%s learner=%s report_id=%s chars=%d",
        chat_id,
        learner_slug,
        report_id,
        len(reason),
    )
    await message.reply_text(thank_you(language))


def fetch_joke(config: Config) -> zart.Joke | None:
    """Ask the zart LLM job for one joke on a fresh client (blocking; run in a thread)."""
    client = LLMClient(config)
    try:
        return zart.tell_joke(client)
    finally:
        client.close()


def format_joke(joke: zart.Joke) -> str:
    """Render one joke and its Ukrainian translation as coach Markdown."""
    return f"**{joke.polish}**\n\n{joke.ukrainian}"


async def zart_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the hidden ``/zart`` easter egg: one street-slang joke, DM only.

    The joke job is a sync LLM call, so it runs off the event loop. The group only gets
    the one-line nudge back to the DM; a failed job gets the one-line apology.
    """
    config = _config_of(context)
    gated = _gate(update, config)
    if gated is None:
        return
    chat_id, chat_type = gated
    message = update.effective_message
    if message is None:
        return
    if chat_type != ChatType.PRIVATE:
        await message.reply_text(_GROUP_NUDGE)
        return

    learner = config.learner_for_chat(chat_id)
    language = learner.coach_language if learner else DEFAULT_COACH_LANGUAGE
    joke = await asyncio.to_thread(fetch_joke, config)
    if joke is None:
        log.warning("zart job failed chat_id=%s", chat_id)
        await message.reply_text(coach_failed(language))
        return
    log.info("zart joke sent chat_id=%s", chat_id)
    await _send_coach_reply(message, format_joke(joke), chat_id=chat_id)


async def _dm_command_target(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> tuple[Config, int, Any, LearnerConfig | None, str] | None:
    """Gate a DM-only learner command; return config, chat, message, learner and language.

    Returns None when the update is gated out or came from a group. A group command gets the
    one-line nudge back to the DM, the same as ``/zglos`` and ``/zart``.
    """
    config = _config_of(context)
    gated = _gate(update, config)
    if gated is None:
        return None
    chat_id, chat_type = gated
    message = update.effective_message
    if message is None:
        return None
    if chat_type != ChatType.PRIVATE:
        await message.reply_text(_GROUP_NUDGE)
        return None
    learner = config.learner_for_chat(chat_id)
    language = learner.coach_language if learner else DEFAULT_COACH_LANGUAGE
    return config, chat_id, message, learner, language


async def dalej_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle ``/dalej``: forward the next-item command to the open material talk, DM only.

    The open talk must be a fresh talk about a material; an idle talk closes lazily and a
    free talk or no talk at all gets the Work-button line. The command goes through
    :func:`handle_dm` so the mode's ``on_reply`` answers first, as any other DM would.
    """
    target = await _dm_command_target(update, context)
    if target is None:
        return
    config, chat_id, message, learner, language = target
    if learner is None:
        log.info("dalej without a registered learner chat_id=%s", chat_id)
        await message.reply_text(no_open_talk(language))
        return
    talk = await asyncio.to_thread(open_material_talk_for, config, learner)
    if talk is None:
        log.info("dalej without an open material talk chat_id=%s learner=%s", chat_id, learner.key)
        await message.reply_text(no_open_talk(language))
        return
    reply = await asyncio.to_thread(handle_dm, config, learner, chat_id, "/dalej")
    log.info("dalej forwarded chat_id=%s learner=%s talk_id=%s", chat_id, learner.key, talk.id)
    await _send_dm_reply(message, reply, config=config, learner=learner, chat_id=chat_id)


async def koniec_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle ``/koniec``: close the open talk now, DM only.

    The sync close helper runs off the event loop; with no open talk the learner gets the
    ``nothing_to_close`` line instead of silence.
    """
    target = await _dm_command_target(update, context)
    if target is None:
        return
    config, chat_id, message, learner, language = target
    closed = False
    if learner is not None:
        closed = await asyncio.to_thread(close_open_talk, config, learner)
    log.info("koniec chat_id=%s closed=%s", chat_id, closed)
    await message.reply_text(talk_closed(language) if closed else nothing_to_close(language))


async def pomoc_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle ``/pomoc``: list the learner commands in the coach language, DM only."""
    target = await _dm_command_target(update, context)
    if target is None:
        return
    _config, chat_id, message, _learner, language = target
    log.info("pomoc chat_id=%s", chat_id)
    await message.reply_text(help_text(language))


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log any unhandled handler exception instead of letting it die silently."""
    log.exception("unhandled error while processing update: %s", context.error)


__all__ = [
    "CONFIG_KEY",
    "STARTED_AT_KEY",
    "chat_allowed",
    "close_open_talk",
    "coach_message",
    "compose_echo",
    "dalej_command",
    "fetch_joke",
    "format_joke",
    "handle_dm",
    "is_addressed_to_bot",
    "is_bootstrap_mode",
    "koniec_command",
    "mode_for",
    "on_error",
    "open_free_talk_from_start",
    "open_material_talk_for",
    "open_talk_from_start",
    "parse_start_free",
    "parse_start_material",
    "pomoc_command",
    "start_command",
    "status_command",
    "strip_bot_mention",
    "transcribe_voice",
    "voice_message",
    "zart_command",
    "zglos_command",
]
