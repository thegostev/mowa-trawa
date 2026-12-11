"""Tests for babciobot.delivery.markdown — model Markdown to Telegram HTML.

The coach writes Markdown; Telegram renders none of it. Everything is HTML-escaped first, so
a model that emits ``<b>`` shows it literally, and only balanced markers become tags.
"""

from __future__ import annotations

from babciobot.delivery.markdown import markdown_to_html


def test_bold_and_italic_become_tags():
    assert (
        markdown_to_html("**Idę do sklepu.** To *ważne*.")
        == "<b>Idę do sklepu.</b> To <i>ważne</i>."
    )


def test_underscore_markers_work_too():
    assert markdown_to_html("__Mocno__ i _delikatnie_") == "<b>Mocno</b> i <i>delikatnie</i>"


def test_bold_italic_nesting():
    assert markdown_to_html("***Bardzo ważne***") == "<b><i>Bardzo ważne</i></b>"


def test_strikethrough():
    assert markdown_to_html("~~stare~~ nowe") == "<s>stare</s> nowe"


def test_inline_code_keeps_its_content_literal():
    assert (
        markdown_to_html("Użyj `**nie bold**` dosłownie")
        == "Użyj <code>**nie bold**</code> dosłownie"
    )


def test_fenced_code_block_becomes_pre_and_escapes_its_content():
    assert (
        markdown_to_html("```\n**x** <y> & z\n```")
        == "<pre>**x** &lt;y&gt; &amp; z</pre>"
    )


def test_model_html_is_escaped_not_executed():
    assert (
        markdown_to_html("<b>nie</b> & <script>x</script>")
        == "&lt;b&gt;nie&lt;/b&gt; &amp; &lt;script&gt;x&lt;/script&gt;"
    )


def test_link_becomes_an_anchor():
    assert (
        markdown_to_html("[Słownik](https://example.com/a?b=1&c=2)")
        == '<a href="https://example.com/a?b=1&amp;c=2">Słownik</a>'
    )


def test_heading_becomes_bold_and_bullets_get_a_dot():
    assert markdown_to_html("## Plan\n- punkt") == "<b>Plan</b>\n• punkt"


def test_unmatched_markers_stay_literal():
    assert markdown_to_html("**niedomknięte") == "**niedomknięte"


def test_a_lone_asterisk_in_text_is_left_alone():
    assert markdown_to_html("2 * 3 = 6") == "2 * 3 = 6"


def test_plain_text_is_unchanged():
    assert markdown_to_html("Dzień dobry!") == "Dzień dobry!"
