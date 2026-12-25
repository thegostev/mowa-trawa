"""The hidden ``/zart`` easter egg: one Polish street-slang joke with its translation.

No Telegram wiring here yet: this module owns the ``zart`` LLM job and its committed
prompt. Every model attempt is logged under job ``zart`` in ``llm_calls``, and a prompt
or model failure returns ``None`` so the easter egg never breaks the bot.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints

LOG = logging.getLogger(__name__)

#: The ``[models]`` job every joke request is logged under.
JOB = "zart"
PROMPT_FILE = "zart.md"
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / PROMPT_FILE


class PromptError(Exception):
    """The zart prompt file is missing or empty."""


@dataclass(frozen=True)
class Joke:
    """One Polish street-slang joke with its Ukrainian translation."""

    polish: str
    ukrainian: str


JokeText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _JokeReply(BaseModel):
    """JSON edge for the zart LLM job."""

    polish: JokeText = Field(description="The Polish street-slang joke.")
    ukrainian: JokeText = Field(description="Its natural Ukrainian translation.")


def read_prompt(path: Path | None = None) -> str:
    """Read the committed ``prompts/zart.md``, stripped.

    Args:
        path: Override the committed prompt (tests).

    Raises:
        PromptError: if the file cannot be read or is empty.
    """
    resolved = PROMPT_PATH if path is None else Path(path)
    try:
        text = resolved.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PromptError(f"Zart prompt not found at {resolved}: {exc}") from exc
    if not text:
        raise PromptError(f"Zart prompt at {resolved} is empty.")
    return text


def tell_joke(client: Any, *, prompt_path: Path | None = None) -> Joke | None:
    """Ask the ``zart`` LLM job for one street-slang joke and its translation.

    Returns None when the prompt cannot be read or the model call fails.

    Args:
        client: An ``LLMClient`` (or fake) whose ``complete_json`` logs each attempt.
        prompt_path: Override the committed prompt (tests).
    """
    try:
        prompt = read_prompt(prompt_path)
    except PromptError as exc:
        LOG.warning("zart job skipped: %s", exc)
        return None
    try:
        reply = client.complete_json(
            JOB,
            [{"role": "user", "content": prompt}],
            _JokeReply,
        )
    except Exception as exc:  # noqa: BLE001 - the easter egg must never break the bot
        LOG.warning("zart job failed: %s: %s", type(exc).__name__, exc)
        return None
    return Joke(polish=reply.polish, ukrainian=reply.ukrainian)
