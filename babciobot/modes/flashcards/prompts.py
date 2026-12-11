"""Load and fill the committed flashcards prompt files.

Prompts are files under ``prompts/`` (AGENTS.md), never strings in code. This module only
reads a template and replaces its slots; the LLM transport lives in
:mod:`babciobot.modes.flashcards.generate`.
"""

from __future__ import annotations

from pathlib import Path

GENERATE_PROMPT = "flashcards_generate.md"
CHECK_PROMPT = "flashcards_check.md"

_PROMPT_DIR = "prompts"


class PromptError(Exception):
    """A flashcards prompt file is missing or empty."""


def read_prompt(repo_root: Path, name: str) -> str:
    """Read one committed prompt template, stripped.

    Args:
        repo_root: Repository root that holds ``prompts/``.
        name: File name such as ``flashcards_generate.md``.

    Raises:
        PromptError: if the file cannot be read or is empty.
    """
    path = Path(repo_root) / _PROMPT_DIR / name
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PromptError(f"Flashcards prompt not found at {path}: {exc}") from exc
    if not text:
        raise PromptError(f"Flashcards prompt at {path} is empty.")
    return text


def _fill(template: str, values: dict[str, str]) -> str:
    """Replace every ``{{key}}`` slot in a template."""
    filled = template
    for key, value in values.items():
        filled = filled.replace(f"{{{{{key}}}}}", value)
    return filled


def render_generate_prompt(
    template: str,
    *,
    count: int,
    min_words: int,
    max_words: int,
    used: tuple[str, ...],
) -> str:
    """Fill the writer prompt with the run's count, word range and used sentences."""
    used_text = "\n".join(f"- {sentence}" for sentence in used) or "(none yet)"
    return _fill(
        template,
        {
            "count": str(count),
            "min_words": str(min_words),
            "max_words": str(max_words),
            "used": used_text,
        },
    )


def render_check_prompt(template: str, pairs: tuple[tuple[str, str], ...]) -> str:
    """Fill the checker prompt with numbered Ukrainian/Polish pairs."""
    lines = [
        f"{index}. Ukrainian: {ukrainian}\n   Polish: {polish}"
        for index, (ukrainian, polish) in enumerate(pairs)
    ]
    return _fill(template, {"pairs": "\n".join(lines)})
