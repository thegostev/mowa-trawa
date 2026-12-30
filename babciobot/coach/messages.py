"""Short coach-voice lines for commands that need no LLM (ADR 0002).

``/zglos`` is instant and free: the bot thanks the learner and, when the reason is missing,
asks for it, in the language the coach speaks to that learner. A Work button tap (LAG-1169)
gets one short line naming the material the talk is about, and an unknown material gets
one line saying so. ``/pomoc`` and ``/koniec`` have their own lines below.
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

_FREE_TALK_OPENED: dict[str, str] = {
    "uk": "Розмовляємо з тренером. Про що хочеш поговорити?",
    "pl": "Rozmawiamy z trenerem. O czym chcesz porozmawiać?",
    "en": "Let's chat with the coach. What would you like to talk about?",
    "ru": "Разговариваем с тренером. О чём хочешь поговорить?",
}

_ASK_ON_RETURN: dict[str, str] = {
    "uk": "Куди надіслати твоє повідомлення?",
    "pl": "Gdzie wysłać twoją wiadomość?",
    "en": "Where should I send your message?",
    "ru": "Куда отправить твоё сообщение?",
}

_CONTINUE_BUTTON: dict[str, str] = {
    "uk": "Продовжити: #{material_id} — {label}",
    "pl": "Kontynuuj: #{material_id} — {label}",
    "en": "Continue: #{material_id} — {label}",
    "ru": "Продолжить: #{material_id} — {label}",
}

_FREE_TALK_BUTTON: dict[str, str] = {
    "uk": "Поговорити з тренером",
    "pl": "Porozmawiać z trenerem",
    "en": "Talk to the coach",
    "ru": "Поговорить с тренером",
}

_UNKNOWN_MATERIAL: dict[str, str] = {
    "uk": "Не бачу такого матеріалу — відкрий його кнопкою «Заряджай» у групі.",
    "pl": "Nie widzę takiego materiału — otwórz go przyciskiem «Заряджай» w grupie.",
    "en": "I can't find that material — open it with the «Заряджай» button in the group.",
    "ru": "Не вижу такого материала — открой его кнопкой «Заряджай» в группе.",
}

_NO_OPEN_TALK: dict[str, str] = {
    "uk": "Немає відкритої розмови. Відкрий матеріал кнопкою «Заряджай» у групі.",
    "pl": "Nie ma otwartej rozmowy. Otwórz materiał przyciskiem «Заряджай» w grupie.",
    "en": "There is no open talk. Open a material with the «Заряджай» button in the group.",
    "ru": "Нет открытого разговора. Открой материал кнопкой «Заряджай» в группе.",
}

_HELP: dict[str, str] = {
    "uk": (
        "Команди, які я розумію:\n\n"
        "/dalej — наступний елемент\n"
        "/zglos <причина> — повідомити, що моя польська неправильна\n"
        "/koniec — закрити відкриту розмову\n"
        "/pomoc — показати цей список"
    ),
    "pl": (
        "Komendy, które rozumiem:\n\n"
        "/dalej — następny element\n"
        "/zglos <powód> — zgłosić, że mój polski jest niepoprawny\n"
        "/koniec — zamknąć otwartą rozmowę\n"
        "/pomoc — pokazać tę listę"
    ),
    "en": (
        "Commands I understand:\n\n"
        "/dalej — next item\n"
        "/zglos <reason> — report that my Polish is wrong\n"
        "/koniec — close the open talk\n"
        "/pomoc — show this list"
    ),
    "ru": (
        "Команды, которые я понимаю:\n\n"
        "/dalej — следующий элемент\n"
        "/zglos <причина> — сообщить, что мой польский неправильный\n"
        "/koniec — закрыть открытый разговор\n"
        "/pomoc — показать этот список"
    ),
}

_TALK_CLOSED: dict[str, str] = {
    "uk": "Розмову закрито. Щоб повернутися, натисни «Заряджай» у групі.",
    "pl": "Rozmowa zamknięta. Żeby wrócić, naciśnij «Заряджай» w grupie.",
    "en": "The talk is closed. To come back, tap «Заряджай» in the group.",
    "ru": "Разговор закрыт. Чтобы вернуться, нажми «Заряджай» в группе.",
}

_NOTHING_TO_CLOSE: dict[str, str] = {
    "uk": "Зараз немає відкритої розмови — закривати нічого.",
    "pl": "Teraz nie ma otwartej rozmowy — nie ma czego zamykać.",
    "en": "There is no open talk right now — nothing to close.",
    "ru": "Сейчас нет открытого разговора — закрывать нечего.",
}

_VOICE_TOO_LONG: dict[str, str] = {
    "uk": "Голосове задовге — максимум {max_seconds} с. Надішли його частинами.",
    "pl": "Wiadomość głosowa jest za długa — maksymalnie {max_seconds} s. Wyślij ją w częściach.",
    "en": "The voice note is too long — {max_seconds} s max. Send it in parts.",
    "ru": "Голосовое слишком длинное — максимум {max_seconds} с. Отправь его частями.",
}

_VOICE_BUSY: dict[str, str] = {
    "uk": "Ще обробляю попереднє голосове — спробуй за хвилину.",
    "pl": "Jeszcze przetwarzam poprzednią wiadomość głosową — spróbuj za minutę.",
    "en": "I'm still processing the previous voice note — try again in a minute.",
    "ru": "Ещё обрабатываю предыдущее голосовое — попробуй через минуту.",
}

_VOICE_UNCLEAR: dict[str, str] = {
    "uk": "Не вдалося розібрати це голосове — спробуй ще раз.",
    "pl": "Nie udało się rozpoznać tej wiadomości głosowej — spróbuj jeszcze raz.",
    "en": "I couldn't make out that voice note — try again.",
    "ru": "Не удалось разобрать это голосовое — попробуй ещё раз.",
}

_PRONUNCIATION_COACH: dict[str, str] = {
    "uk": "🗣 Тренер вимови",
    "pl": "🗣 Trener wymowy",
    "en": "🗣 Pronunciation coach",
    "ru": "🗣 Тренер произношения",
}

_COACH_FAILED: dict[str, str] = {
    "uk": "Зараз не можу відповісти — спробуй ще раз за хвилину.",
    "pl": "Teraz nie mogę odpowiedzieć — spróbuj jeszcze raz za chwilę.",
    "en": "I can't answer right now — try again in a minute.",
    "ru": "Сейчас не могу ответить — попробуй ещё раз через минуту.",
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


def free_talk_opened(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the one short line confirming ``/start f`` opened the free chat."""
    return _line(_FREE_TALK_OPENED, coach_language)


def ask_on_return(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the prompt asking where to answer a DM kept for ask-on-return."""
    return _line(_ASK_ON_RETURN, coach_language)


def continue_talk_button(
    *, material_id: int, mode: str, coach_language: str = DEFAULT_COACH_LANGUAGE
) -> str:
    """Return the ask-on-return button label that reopens the latest material talk."""
    template = _line(_CONTINUE_BUTTON, coach_language)
    return template.format(
        material_id=material_id, label=_mode_label(mode, coach_language)
    )


def free_talk_button(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the ask-on-return button label that opens the free chat."""
    return _line(_FREE_TALK_BUTTON, coach_language)


def no_open_talk(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the line for a DM with no open talk: point at the Work button."""
    return _line(_NO_OPEN_TALK, coach_language)


def help_text(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the ``/pomoc`` help text listing every visible learner command."""
    return _line(_HELP, coach_language)


def talk_closed(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the line confirming ``/koniec`` closed the open talk."""
    return _line(_TALK_CLOSED, coach_language)


def nothing_to_close(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the line for ``/koniec`` when the learner has no open talk."""
    return _line(_NOTHING_TO_CLOSE, coach_language)


def coach_failed(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the apologetic line when the model call failed, so the DM is not silent."""
    return _line(_COACH_FAILED, coach_language)


def voice_too_long(
    max_seconds: int, coach_language: str = DEFAULT_COACH_LANGUAGE
) -> str:
    """Return the line asking for a voice answer to be sent in parts."""
    return _line(_VOICE_TOO_LONG, coach_language).format(max_seconds=max_seconds)


def voice_busy(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the line for a voice note that arrived while another is being processed."""
    return _line(_VOICE_BUSY, coach_language)


def voice_unclear(coach_language: str = DEFAULT_COACH_LANGUAGE) -> str:
    """Return the line for a voice note that could not be transcribed."""
    return _line(_VOICE_UNCLEAR, coach_language)


def pronunciation_coach(
    hint: str, coach_language: str = DEFAULT_COACH_LANGUAGE
) -> str:
    """Return the separate message that marks the hint as the pronunciation coach."""
    return f"**{_line(_PRONUNCIATION_COACH, coach_language)}**\n\n{hint}"
