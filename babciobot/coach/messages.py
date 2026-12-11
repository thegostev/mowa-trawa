"""Short coach-voice lines for commands that need no LLM (ADR 0002).

``/zglos`` is instant and free: the bot thanks the learner and, when the reason is missing,
asks for it, in the language the coach speaks to that learner. A Work button tap (LAG-1169)
gets one short line naming the material the talk is about, and an unknown material gets
one line saying so.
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

_TALK_OPENED: dict[str, str] = {
    "uk": "Розмовляємо про матеріал #{material_id} — {label}.",
    "pl": "Rozmawiamy o materiale #{material_id} — {label}.",
    "en": "Let's talk about material #{material_id} — {label}.",
    "ru": "Говорим о материале #{material_id} — {label}.",
}

_UNKNOWN_MATERIAL: dict[str, str] = {
    "uk": "Не бачу такого матеріалу — відкрий його кнопкою «Заряджай» у групі.",
    "pl": "Nie widzę takiego materiału — otwórz go przyciskiem «Заряджай» w grupie.",
    "en": "I can't find that material — open it with the «Заряджай» button in the group.",
    "ru": "Не вижу такого материала — открой его кнопкой «Заряджай» в группе.",
}

_MODE_LABELS: dict[str, dict[str, str]] = {
    "flashcards": {
        "uk": "флешкартки",
        "pl": "fiszki",
        "en": "flashcards",
        "ru": "флешкарточки",
    },
    "picture": {
        "uk": "опис малюнка",
        "pl": "opis obrazka",
        "en": "picture description",
        "ru": "описание картинки",
    },
    "presentation": {
        "uk": "презентація",
        "pl": "prezentacja",
        "en": "presentation",
        "ru": "презентация",
    },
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


def _mode_label(mode: str, coach_language: str) -> str:
    """Return the coach-language name of a mode, falling back to its code name."""
    labels = _MODE_LABELS.get(mode)
    if labels is None:
        return mode
    return labels.get(coach_language, labels[DEFAULT_COACH_LANGUAGE])


def talk_opened(
    *,
    material_id: int,
    mode: str,
    coach_language: str = DEFAULT_COACH_LANGUAGE,
) -> str:
    """Return the one short line naming the material a Work button tap opened."""
    template = _line(_TALK_OPENED, coach_language)
    return template.format(
        material_id=material_id, label=_mode_label(mode, coach_language)
    )


def unknown_material(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the one line for a Work button pointing at a material we never saw."""
    return _line(_UNKNOWN_MATERIAL, coach_language)
