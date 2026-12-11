"""Turn the model's Markdown into the small HTML subset Telegram renders.

The coach writes Markdown (``**bold**``, lists, code); a plain ``reply_text`` shows the
markers instead of formatting them. Everything is HTML-escaped first, so any ``<b>`` the
model emits stays literal text, and only balanced markers become tags — an unmatched
``**`` is simply shown. Fenced and inline code are stashed before formatting so their
content stays exactly as written.
"""

from __future__ import annotations

import html
import re

#: The parse mode these strings are safe to send with.
PARSE_MODE = "HTML"

_PLACEHOLDER = "\x00{}\x00"

_CODE_BLOCK = re.compile(r"```[a-zA-Z0-9_+-]*[ \t]*\n?(.*?)```", re.S)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_HEADING = re.compile(r"^#{1,6}[ \t]+(.+)$", re.M)
_BULLET = re.compile(r"^[ \t]*[-*+][ \t]+", re.M)
_QUOTE = re.compile(r"^>[ \t]?", re.M)
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
_BOLD_ITALIC = re.compile(r"\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*", re.S)
_BOLD_STAR = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.S)
_BOLD_UNDER = re.compile(r"(?<![\w])__(?=\S)(.+?)(?<=\S)__(?![\w])", re.S)
_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~", re.S)
_ITALIC_STAR = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")
_ITALIC_UNDER = re.compile(r"(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])")


def _stash(store: list[str], rendered: str) -> str:
    """Remember one already-rendered fragment and return its placeholder."""
    store.append(rendered)
    return _PLACEHOLDER.format(len(store) - 1)


def markdown_to_html(text: str) -> str:
    """Convert one coach reply to Telegram-flavoured HTML.

    Supports bold (``**``/``__``), italic (``*``/``_``), strikethrough, inline code, fenced
    code blocks, links, headings and bullet lists. Anything else stays literal.

    Args:
        text: The model's reply, as written.

    Returns:
        A string safe to send with ``parse_mode="HTML"``.
    """
    rendered = html.escape(text, quote=False)
    stash: list[str] = []

    rendered = _CODE_BLOCK.sub(
        lambda match: _stash(stash, f"<pre>{match.group(1).strip(chr(10))}</pre>"),
        rendered,
    )
    rendered = _INLINE_CODE.sub(
        lambda match: _stash(stash, f"<code>{match.group(1)}</code>"), rendered
    )

    rendered = _HEADING.sub(lambda match: f"<b>{match.group(1)}</b>", rendered)
    rendered = _QUOTE.sub("▎ ", rendered)
    rendered = _BULLET.sub("• ", rendered)
    rendered = _LINK.sub(
        lambda match: (
            f'<a href="{match.group(2).replace(chr(34), "&quot;")}">{match.group(1)}</a>'
        ),
        rendered,
    )

    rendered = _BOLD_ITALIC.sub(r"<b><i>\1</i></b>", rendered)
    rendered = _BOLD_STAR.sub(r"<b>\1</b>", rendered)
    rendered = _BOLD_UNDER.sub(r"<b>\1</b>", rendered)
    rendered = _STRIKE.sub(r"<s>\1</s>", rendered)
    rendered = _ITALIC_STAR.sub(r"<i>\1</i>", rendered)
    rendered = _ITALIC_UNDER.sub(r"<i>\1</i>", rendered)

    for index, fragment in enumerate(stash):
        rendered = rendered.replace(_PLACEHOLDER.format(index), fragment)
    return rendered
