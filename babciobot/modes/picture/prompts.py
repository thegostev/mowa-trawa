"""Read the committed picture prompt file (AGENTS.md: prompts live in ``prompts/``)."""

from __future__ import annotations

from pathlib import Path

SCENE_PROMPT = "picture_scene.md"

_PROMPT_DIR = "prompts"


class PromptError(Exception):
    """The picture prompt file is missing or empty."""


def read_prompt(repo_root: Path, name: str) -> str:
    """Read one committed prompt template, stripped.

    Args:
        repo_root: Repository root that holds ``prompts/``.
        name: File name such as ``picture_scene.md``.

    Raises:
        PromptError: if the file cannot be read or is empty.
    """
    path = Path(repo_root) / _PROMPT_DIR / name
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PromptError(f"Picture prompt not found at {path}: {exc}") from exc
    if not text:
        raise PromptError(f"Picture prompt at {path} is empty.")
    return text
