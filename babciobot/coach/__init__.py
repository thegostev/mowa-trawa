"""Coach persona and the pure prompt-building API the reply loop will use."""

from babciobot.coach.exam import days_left
from babciobot.coach.persona import (
    DEFAULT_COACH_LANGUAGE,
    PROMPT_PATH,
    SUPPORTED_COACH_LANGUAGES,
    CoachLanguageError,
    PersonaError,
    coach_system_prompt,
    compose_system_prompt,
    language_name,
    load_persona_text,
)

__all__ = [
    "DEFAULT_COACH_LANGUAGE",
    "PROMPT_PATH",
    "SUPPORTED_COACH_LANGUAGES",
    "CoachLanguageError",
    "PersonaError",
    "coach_system_prompt",
    "compose_system_prompt",
    "days_left",
    "language_name",
    "load_persona_text",
]
