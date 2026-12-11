"""Gemini pronunciation hint for a voice answer (ADR 0004).

One Gemini audio call per note, shown only as a hint and never as a score. The hint is
best effort by design: a missing key, a refusal, a timeout or an empty answer all return
None, so the coach's answer still goes out. Every attempt is logged as ``llm_calls`` job
``pronunciation``.

The key is resolved from the environment/.env first, then from the macOS Keychain item
``gemini-api-key`` — the bot runs under launchd and never sees a manual export.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from babciobot.config import Config, ConfigError, get_secret
from babciobot.speech.call_log import SqliteSpeechCallLog

LOG = logging.getLogger(__name__)

JOB = "pronunciation"
KEY_ENV_VAR = "GEMINI_API_KEY"
KEYCHAIN_SERVICE = "gemini-api-key"
AUDIO_MIME = "audio/wav"
PROMPT_FILE = "pronunciation_hint.md"

_LANGUAGE_NAMES = {
    "uk": "Ukrainian",
    "pl": "Polish",
    "en": "English",
    "ru": "Russian",
}


class HintError(Exception):
    """The model returned no usable hint text."""


def pronunciation_hint(
    config: Config,
    wav: Path,
    coach_language: str,
    *,
    client: Any = None,
    log: SqliteSpeechCallLog | None = None,
) -> str | None:
    """Return a short pronunciation hint, or None when disabled or anything fails.

    Args:
        config: Loaded config; ``[speech]`` supplies the switch, model and timeout.
        wav: The learner's converted voice note.
        coach_language: Language code the hint must be written in.
        client: Inject a ``google.genai.Client``-compatible fake (tests).
        log: Inject a call log (tests); defaults to the SQLite ``llm_calls`` writer.
    """
    if not config.speech.hint_enabled:
        return None
    model = config.speech.hint_model
    started = time.monotonic()
    call_log = log if log is not None else SqliteSpeechCallLog(config.storage.db_path)
    try:
        if client is None:
            api_key = _resolve_key(config)
            if api_key is None:
                LOG.warning("pronunciation hint skipped: no GEMINI_API_KEY")
                return None
            client = _build_client(api_key, config.speech.hint_timeout_seconds)
        prompt = _read_prompt(config.repo_root).replace(
            "{{language}}", _LANGUAGE_NAMES.get(coach_language, "Ukrainian")
        )
        text = _ask(client, model, wav.read_bytes(), prompt)
    except Exception as exc:  # noqa: BLE001 - a hint must never break the answer
        LOG.warning("pronunciation hint failed: %s: %s", type(exc).__name__, exc)
        _log(call_log, model, "error", started, error=str(exc))
        return None
    if not text:
        _log(call_log, model, "error", started, error="empty hint")
        return None
    _log(call_log, model, "ok", started, preview=text)
    return text


def _ask(client: Any, model: str, audio: bytes, prompt: str) -> str:
    """Send the audio and the prompt to Gemini and return the answer text."""
    from google.genai import types

    response = client.models.generate_content(
        model=model,
        contents=[prompt, types.Part.from_bytes(data=audio, mime_type=AUDIO_MIME)],
    )
    return _extract_text(response)


def _extract_text(response: Any) -> str:
    """Pull the answer text out of a Gemini response.

    Raises:
        HintError: if no candidate carries text.
    """
    direct = getattr(response, "text", None)
    if direct:
        return str(direct).strip()
    for candidate in getattr(response, "candidates", None) or []:
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or []:
            text = getattr(part, "text", None)
            if text:
                return str(text).strip()
    raise HintError("Gemini returned no hint text")


def _resolve_key(config: Config) -> str | None:
    """Resolve the Gemini key from env/.env, then the macOS Keychain."""
    try:
        return get_secret(config, KEY_ENV_VAR)
    except ConfigError:
        pass
    try:
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-s",
                KEYCHAIN_SERVICE,
                "-a",
                os.environ.get("USER", ""),
                "-w",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    key = result.stdout.strip()
    return key or None


def _build_client(api_key: str, timeout_seconds: float) -> Any:
    """Build the real SDK client; imported lazily so tests need no SDK internals."""
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
    )


def _read_prompt(repo_root: Path) -> str:
    """Read the committed pronunciation prompt."""
    return (Path(repo_root) / "prompts" / PROMPT_FILE).read_text(encoding="utf-8").strip()


def _log(
    log: SqliteSpeechCallLog,
    model: str,
    status: str,
    started: float,
    *,
    error: str | None = None,
    preview: str | None = None,
) -> None:
    """Write one attempt row; a log failure must not break the answer either."""
    try:
        log.log(
            job=JOB,
            model=model,
            attempt=1,
            status=status,
            latency_ms=int((time.monotonic() - started) * 1000),
            error=error,
            response_preview=preview,
        )
    except Exception as exc:  # noqa: BLE001
        LOG.warning("could not log pronunciation hint: %s", exc)
