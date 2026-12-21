"""The hidden ``/chuj`` easter egg: one Polish street-slang joke with its translation.

No Telegram wiring here yet: this module owns the ``chuj`` LLM job and its committed
prompt. Every model attempt is logged under job ``chuj`` in ``llm_calls``, and a prompt
or model failure returns ``None`` so the easter egg never breaks the bot.
"""

from __future__ import annotations

import logging
from pathlib import Path

LOG = logging.getLogger(__name__)

#: The ``[models]`` job every joke request is logged under.
JOB = "chuj"
PROMPT_FILE = "chuj.md"
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / PROMPT_FILE


class PromptError(Exception):
    """The chuj prompt file is missing or empty."""


def read_prompt(path: Path | None = None) -> str:
    """Read the committed ``prompts/chuj.md``, stripped.

    Args:
        path: Override the committed prompt (tests).

    Raises:
        PromptError: if the file cannot be read or is empty.
    """
    resolved = PROMPT_PATH if path is None else Path(path)
    try:
        text = resolved.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PromptError(f"Chuj prompt not found at {resolved}: {exc}") from exc
    if not text:
        raise PromptError(f"Chuj prompt at {resolved} is empty.")
    return text
