"""HTML rendering for delivery: escaping and Telegram spoiler wrapping."""

from __future__ import annotations

import html
import re
from collections.abc import Sequence


def render_spoiler(text: str, hidden: Sequence[str]) -> str:
    """Escape ``text`` for HTML and wrap each hidden fragment in ``<tg-spoiler>``.

    Fragments are matched longest-first in one regex pass, so two overlapping fragments
    never produce nested tags.

    Raises:
        ValueError: if ``hidden`` is empty or a fragment does not occur in ``text``.
    """
    fragments = sorted(
        {html.escape(part, quote=False) for part in hidden if part}, key=len, reverse=True
    )
    if not fragments:
        raise ValueError("post_spoiler needs at least one non-empty hidden fragment.")
    pattern = re.compile("|".join(re.escape(fragment) for fragment in fragments))
    seen: set[str] = set()

    def _wrap(match: re.Match[str]) -> str:
        seen.add(match.group(0))
        return f"<tg-spoiler>{match.group(0)}</tg-spoiler>"

    rendered = pattern.sub(_wrap, html.escape(text, quote=False))
    missing = [part for part in hidden if html.escape(part, quote=False) not in seen]
    if missing:
        raise ValueError(f"hidden fragment(s) not found in the text: {missing!r}")
    return rendered
