"""Offline tests for the dead-man ping sender (LAG-1216).

Every test injects a fake transport, so none needs the network: the ping must work exactly
when a URL is set, never crash a caller, and never log the URL — it is a secret that can
silence the alert.
"""

from __future__ import annotations

import logging
import os
import urllib.error

import pytest

from babciobot.config import replace
from babciobot.healthcheck import (
    BOT_CHECK,
    Healthcheck,
    env_var_for,
    failure_url,
    ping_for_exit_code,
    resolve_url,
)


@pytest.fixture(autouse=True)
def _no_ping_env(monkeypatch):
    """Keep ping-URL variables out of the process env, so tests never see each other's."""
    for name in list(os.environ):
        if name.startswith("HEALTHCHECK_URL_"):
            monkeypatch.delenv(name, raising=False)


class FakeSender:
    """A transport that records endpoints and can be told to fail like a service would."""

    def __init__(self, error: Exception | None = None) -> None:
        self.endpoints: list[tuple[str, float]] = []
        self._error = error

    def __call__(self, endpoint: str, timeout: float) -> int:
        """Record the call, then raise or succeed like the real transport."""
        self.endpoints.append((endpoint, timeout))
        if self._error is not None:
            raise self._error
        return 200


def _config(tmp_config, **kwargs):
    """Return the test config with ``[healthchecks]`` values over the defaults."""
    return replace(tmp_config, healthchecks=replace(tmp_config.healthchecks, **kwargs))


# ------------------------------------------------------------------- naming and URL


def test_env_var_naming_folds_everything_but_alphanumerics(tmp_config) -> None:
    """A check name maps to ``HEALTHCHECK_URL_<NAME>`` with ``-`` folded to ``_``."""
    assert env_var_for(BOT_CHECK) == "HEALTHCHECK_URL_BOT"
    assert env_var_for("flashcards") == "HEALTHCHECK_URL_FLASHCARDS"
    assert env_var_for("picture-mode") == "HEALTHCHECK_URL_PICTURE_MODE"


def test_resolve_url_reads_the_environment(monkeypatch, tmp_config) -> None:
    """The URL comes from the process environment when it is set there."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    assert resolve_url(tmp_config, BOT_CHECK) == "https://hc-ping.com/abc"


def test_resolve_url_falls_back_to_the_env_file(monkeypatch, tmp_path, tmp_config) -> None:
    """With no process variable, the ``[secrets] env_path`` file is read like for the token."""
    monkeypatch.delenv("HEALTHCHECK_URL_BOT", raising=False)
    (tmp_path / ".env").write_text("# comment\nHEALTHCHECK_URL_BOT=https://hc-ping.com/xyz\n")
    config = replace(tmp_config, secrets=replace(tmp_config.secrets, env_path=tmp_path / ".env"))
    assert resolve_url(config, BOT_CHECK) == "https://hc-ping.com/xyz"


def test_resolve_url_returns_none_when_not_set_up(monkeypatch, tmp_config) -> None:
    """A missing or empty URL is the shipped state: None, never an exception."""
    monkeypatch.delenv("HEALTHCHECK_URL_BOT", raising=False)
    monkeypatch.delenv("HEALTHCHECK_URL_FLASHCARDS", raising=False)
    assert resolve_url(tmp_config, BOT_CHECK) is None
    assert resolve_url(tmp_config, "flashcards") is None


def test_failure_url_appends_fail_once() -> None:
    """The failure signal is the ``/fail`` endpoint of a ping URL."""
    url = "https://hc-ping.com/abc123"
    assert failure_url(url) == url + "/fail"
    assert failure_url(url + "/") == url + "/fail"


# --------------------------------------------------------------------- the ping itself


def test_ping_sends_to_the_url_when_set(monkeypatch, tmp_config) -> None:
    """A configured check gets one request to its base URL."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    sender = FakeSender()
    result = Healthcheck(tmp_config, BOT_CHECK, sender=sender).ping()

    assert result is True
    assert sender.endpoints == [("https://hc-ping.com/abc", tmp_config.healthchecks.timeout_seconds)]


def test_ping_fail_sends_to_the_fail_endpoint(monkeypatch, tmp_config) -> None:
    """``ping(failed=True)`` hits ``<url>/fail``, the service's failure signal."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    sender = FakeSender()
    Healthcheck(tmp_config, BOT_CHECK, sender=sender).ping(failed=True)
    assert sender.endpoints == [("https://hc-ping.com/abc/fail", sender.endpoints[0][1])]


def test_ping_without_a_url_is_a_silent_noop(monkeypatch, tmp_config) -> None:
    """No URL configured: no transport call, no warning, and the caller carries on."""
    monkeypatch.delenv("HEALTHCHECK_URL_BOT", raising=False)
    sender = FakeSender()
    assert Healthcheck(tmp_config, BOT_CHECK, sender=sender).ping() is False
    assert sender.endpoints == []


def test_ping_when_disabled_in_config_is_a_noop(monkeypatch, tmp_config) -> None:
    """``[healthchecks] enabled = false`` turns the ping off without touching .env."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    sender = FakeSender()
    assert Healthcheck(_config(tmp_config, enabled=False), BOT_CHECK, sender=sender).ping() is False
    assert sender.endpoints == []


def test_configured_reports_whether_a_ping_can_go_out(monkeypatch, tmp_config) -> None:
    """``configured`` is the gate the ping loop uses: URL set and pings enabled."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    monkeypatch.delenv("HEALTHCHECK_URL_FLASHCARDS", raising=False)
    assert Healthcheck(tmp_config, BOT_CHECK, sender=FakeSender()).configured() is True
    assert Healthcheck(tmp_config, "flashcards", sender=FakeSender()).configured() is False
    assert (
        Healthcheck(_config(tmp_config, enabled=False), BOT_CHECK, sender=FakeSender()).configured()
        is False
    )


# ------------------------------------------------------- failure is logged, never raised


def _raising(tmp_config, monkeypatch, error, caplog):
    """Build a check whose transport raises ``error``; return (sender, result)."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abcdef01-2233-4455")
    sender = FakeSender(error)
    with caplog.at_level(logging.WARNING):
        result = Healthcheck(tmp_config, BOT_CHECK, sender=sender).ping()
    return sender, result, caplog


def test_unreachable_service_is_logged_and_swallowed(tmp_config, monkeypatch, caplog) -> None:
    """A transport failure is one WARNING line and the ping counts as not sent."""
    _, result, caplog = _raising(
        tmp_config, monkeypatch, urllib.error.URLError("getaddrinfo failed"), caplog
    )
    assert result is False
    assert "ignored" in caplog.text


def test_service_error_answer_is_logged_and_swallowed(tmp_config, monkeypatch, caplog) -> None:
    """A non-2xx from the service is an HTTPError: logged, never raised."""
    error = urllib.error.HTTPError("https://hc-ping.com/x", 500, "boom", {}, None)
    _, result, caplog = _raising(tmp_config, monkeypatch, error, caplog)
    assert result is False
    assert "HTTP 500" in caplog.text


def test_the_ping_url_never_reaches_the_log(tmp_config, monkeypatch, caplog) -> None:
    """The URL is a bearer secret: log lines carry the check name, never the URL."""
    _, result, caplog = _raising(tmp_config, monkeypatch, OSError("no route"), caplog)
    assert result is False
    assert "hc-ping.com" not in caplog.text
    assert "abcdef01" not in caplog.text
    assert BOT_CHECK in caplog.text


def test_unexpected_error_is_logged_with_traceback(tmp_config, monkeypatch, caplog) -> None:
    """An unknown transport bug must not become a bot bug: logged with a traceback."""
    _, result, caplog = _raising(tmp_config, monkeypatch, KeyError("surprise"), caplog)
    assert result is False
    assert "KeyError" in caplog.text and "unexpected" in caplog.text


# ----------------------------------------------------------------------- mode exit codes


def test_exit_code_zero_pings_success(monkeypatch, tmp_config) -> None:
    """A finished run (exit 0) hits the mode's base URL."""
    monkeypatch.setenv("HEALTHCHECK_URL_FLASHCARDS", "https://hc-ping.com/m1")
    sender = FakeSender()
    assert ping_for_exit_code(tmp_config, "flashcards", 0, sender=sender) is True
    assert sender.endpoints == [("https://hc-ping.com/m1", sender.endpoints[0][1])]


def test_exit_code_one_pings_fail(monkeypatch, tmp_config) -> None:
    """A failed mode run hits ``<url>/fail`` so the service records a failure."""
    monkeypatch.setenv("HEALTHCHECK_URL_FLASHCARDS", "https://hc-ping.com/m1")
    sender = FakeSender()
    assert ping_for_exit_code(tmp_config, "flashcards", 1, sender=sender) is True
    assert sender.endpoints == [("https://hc-ping.com/m1/fail", sender.endpoints[0][1])]


def test_a_mode_without_a_url_never_pings(monkeypatch, tmp_config) -> None:
    """No URL for that mode: the run's exit code stands, no ping sent."""
    monkeypatch.delenv("HEALTHCHECK_URL_PICTURE", raising=False)
    sender = FakeSender()
    assert ping_for_exit_code(tmp_config, "picture", 1, sender=sender) is False
    assert sender.endpoints == []
