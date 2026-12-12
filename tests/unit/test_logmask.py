"""A bot token must never reach a log file, whatever library writes it."""

from __future__ import annotations

import logging

from babciobot.logmask import MaskingFormatter, mask_secrets

TOKEN = "8758882471:AAESzfC3DjN7zrr3b0ERFUjOMcLBhyBGVSU"


def test_mask_keeps_bot_id_and_first_four_chars_only() -> None:
    """The bot id is public; four chars tell an old token from a new one."""
    assert mask_secrets(f"POST https://api.telegram.org/bot{TOKEN}/getMe") == (
        "POST https://api.telegram.org/bot8758882471:AAES…/getMe"
    )


def test_mask_covers_the_python_telegram_bot_invalid_token_message() -> None:
    """python-telegram-bot puts the whole token in InvalidToken's message."""
    masked = mask_secrets(f"The token `{TOKEN}` was rejected by the server.")
    assert "zfC3DjN7" not in masked
    assert "8758882471:AAES…" in masked


def test_mask_leaves_ordinary_text_alone() -> None:
    """Timestamps, chat ids and ratios are not tokens."""
    text = "2026-12-11 12:31:37 chat_id=-5548314369 ratio 3:1 id=56260866"
    assert mask_secrets(text) == text


def test_mask_shortens_a_healthcheck_ping_url() -> None:
    """A ping URL can silence the dead-man alert, so its UUID never reaches a log."""
    text = "ping failed: https://hc-ping.com/abcdef01-2233-4455-99aa-bbccddeeff00/fail"
    masked = mask_secrets(text)
    assert "abcdef01" in masked  # the first eight characters stay, like the token prefix
    assert "2233-4455" not in masked and "bbccddeeff" not in masked
    assert "https://hc-ping.com/" in masked  # the host alone is enough to read the log


def test_mask_leaves_ordinary_urls_alone() -> None:
    """A URL without a /ping/ path is not a check URL and must not be mangled."""
    text = "answered https://ollama.com/v1/models in 12ms"
    assert mask_secrets(text) == text


def test_formatter_masks_message_args_and_traceback() -> None:
    """Masking happens on the final line, so args and tracebacks are covered too."""
    formatter = MaskingFormatter("%(levelname)s %(message)s")
    try:
        raise RuntimeError(f"The token `{TOKEN}` was rejected by the server.")
    except RuntimeError:
        import sys

        record = logging.LogRecord("httpx", logging.ERROR, __file__, 1, "POST /bot%s/x", (TOKEN,), sys.exc_info())
    out = formatter.format(record)
    assert "zfC3DjN7" not in out
    assert out.count("8758882471:AAES…") == 2


def test_bot_and_mode_run_log_files_both_mask_tokens(tmp_config: object) -> None:
    """Every file handler this project attaches must use the masking formatter."""
    from babciobot.bot.logging_setup import configure_logging
    from babciobot.cli import run_mode

    root = logging.getLogger()
    before = list(root.handlers)
    try:
        configure_logging(tmp_config, console=False)  # type: ignore[arg-type]
        run_mode._configure_logging(tmp_config)  # type: ignore[arg-type]
        ours = [h for h in root.handlers if h not in before]
        assert ours, "expected new file handlers"
        assert all(isinstance(h.formatter, MaskingFormatter) for h in ours)
    finally:
        for handler in [h for h in root.handlers if h not in before]:
            root.removeHandler(handler)
            handler.close()
