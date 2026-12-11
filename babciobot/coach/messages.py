"""Short coach-voice lines for commands that need no LLM (ADR 0002).

``/zglos`` is instant and free: the bot thanks the learner and, when the reason is
missing, asks for it, in the language the coach speaks to that learner.
"""

from __future__ import annotations

from babciobot.coach.persona import DEFAULT_COACH_LANGUAGE

_THANK_YOU: dict[str, str] = {
    "uk": "Дякую! Я перевірю цю польську і виправлю її.",
    "pl": "Dziękuję! Sprawdzę ten polski i go poprawię.",
    "en": "Thank you! I will check that Polish and fix it.",
    "ru": "Спасибо! Я проверю этот польский и исправлю его.",
}

_ASK_REASON: dict[str, str] = {
    "uk": "Напиши, будь ласка, що саме було не так: /zglos <причина>",
    "pl": "Napisz proszę, co dokładnie było nie tak: /zglos <powód>",
    "en": "Please write what was wrong: /zglos <reason>",
    "ru": "Напиши, пожалуйста, что именно было не так: /zglos <причина>",
}


def _line(table: dict[str, str], coach_language: str) -> str:
    """Return the line for a coach language, falling back to the default."""
    return table.get(coach_language, table[DEFAULT_COACH_LANGUAGE])


def thank_you(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the short thanks after a stored error report."""
    return _line(_THANK_YOU, coach_language)


def ask_for_reason(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the short request for a reason when ``/zglos`` had none."""
    return _line(_ASK_REASON, coach_language)
