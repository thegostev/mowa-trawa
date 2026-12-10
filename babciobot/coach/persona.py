"""The coach's versioned persona prompt, composed per learner.

The prompt text lives in ``prompts/coach.md`` so it can be reviewed and versioned like
any other source file. This module only loads it, checks that it carries the language
slot, and fills that slot with the learner's coach language. No LLM call and no Telegram
here: the reply loop is a later issue.
"""

from __future__ import annotations

from pathlib import Path

#: Coach language used when a learner has no ``coach_language`` set.
DEFAULT_COACH_LANGUAGE = "uk"

#: Codes the product supports. Kept in sync with ``config.COACH_LANGUAGES`` by a test.
SUPPORTED_COACH_LANGUAGES: tuple[str, ...] = ("uk", "pl", "en", "ru")

_LANGUAGE_NAMES: dict[str, str] = {
    "uk": "Ukrainian",
    "pl": "Polish",
    "en": "English",
    "ru": "Russian",
}

_PLACEHOLDER = "{{coach_language}}"

#: The one prompt file, resolved from the repo root, not from the current directory.
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "coach.md"


class PersonaError(Exception):
    """The persona prompt file is missing, empty, or lacks the language slot."""


class CoachLanguageError(ValueError):
    """The requested coach language is not one of ``SUPPORTED_COACH_LANGUAGES``."""


def load_persona_text(path: Path | None = None) -> str:
    """Read the versioned persona prompt, stripped, and verify its language slot.

    Args:
        path: Override the committed prompt (tests). Defaults to ``prompts/coach.md``.

    Returns:
        The prompt template, with ``{{coach_language}}`` still in place.

    Raises:
        PersonaError: If the file cannot be read, is empty, or has no language slot.
    """
    resolved = PROMPT_PATH if path is None else Path(path)
    try:
        text = resolved.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PersonaError(
            f"Coach persona prompt not found at {resolved}. It is a committed file in "
            "prompts/coach.md; restore it before starting the coach."
        ) from exc
    if not text:
        raise PersonaError(f"Coach persona prompt at {resolved} is empty.")
    if _PLACEHOLDER not in text:
        raise PersonaError(
            f"Coach persona prompt at {resolved} must contain the language slot "
            f"{_PLACEHOLDER!r} so the learner's coach language can be filled in."
        )
    return text


def language_name(code: str) -> str:
    """Return the English name of a coach language code.

    Args:
        code: One of ``SUPPORTED_COACH_LANGUAGES`` (``uk``, ``pl``, ``en``, ``ru``).

    Returns:
        The name written into the prompt, e.g. ``"Ukrainian"``.

    Raises:
        CoachLanguageError: If the code is not supported, naming the valid codes.
    """
    try:
        return _LANGUAGE_NAMES[code]
    except KeyError as exc:
        supported = ", ".join(SUPPORTED_COACH_LANGUAGES)
        raise CoachLanguageError(
            f"Unsupported coach_language {code!r}. Use one of: {supported} "
            f"(default {DEFAULT_COACH_LANGUAGE})."
        ) from exc


def compose_system_prompt(
    persona_text: str,
    coach_language: str = DEFAULT_COACH_LANGUAGE,
) -> str:
    """Fill the language slot in a persona template.

    Args:
        persona_text: Template returned by :func:`load_persona_text`.
        coach_language: Learner's coach language code.

    Returns:
        The system prompt for one learner. The template is not mutated.

    Raises:
        CoachLanguageError: If ``coach_language`` is not supported.
    """
    return persona_text.replace(_PLACEHOLDER, language_name(coach_language))


def coach_system_prompt(
    coach_language: str = DEFAULT_COACH_LANGUAGE,
    *,
    path: Path | None = None,
) -> str:
    """Load the committed persona and compose the system prompt for one learner.

    Args:
        coach_language: The learner's ``coach_language`` config value.
        path: Override the committed prompt (tests).

    Returns:
        The ready system prompt; pass it to the LLM client when the reply loop lands.

    Raises:
        PersonaError: If the persona prompt cannot be loaded.
        CoachLanguageError: If the language code is not supported.
    """
    return compose_system_prompt(load_persona_text(path), coach_language)
