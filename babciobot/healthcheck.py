"""Dead-man pings to an outside check service — healthchecks.io (LAG-1216).

A dead bot cannot tell anyone it is dead, and neither can a mode run that never starts.
The alerting therefore lives outside this process: an outside service expects a ping every
N minutes (``bot``: 5, grace 10) or at the mode's own schedule (one check per mode) and
alerts Alex by e-mail or push when one does not arrive in time. This module is only the
sending half.

What is pinged when:

* the bot pings ``bot`` from a small repeating job while polling works
  (:mod:`babciobot.bot.healthcheck`);
* each ``run-mode`` pings its own mode's check — ``<url>`` when the run finished with
  exit 0 (including a run skipped by config or dedupe: the check tracks "the scheduler
  fired", not "a material went out") and ``<url>/fail`` on any other exit code.

Rules that keep alerting from becoming a new failure mode:

* The URLs come from ``.env`` through the environment, never git. A check name maps to
  ``HEALTHCHECK_URL_<NAME>``; no URL means no ping, and that is normal, not an error.
* Every failure is logged and swallowed. A ping can never crash the bot or change a mode
  run's exit code.
* The URL is a secret in its own right (anyone holding it can silence the alert): log
  lines print only the check name, and :mod:`babciobot.logmask` masks any URL that
  reaches a log file anyway.

Config (``config.toml``)::

    [healthchecks]
    enabled = true     # false turns every ping off without touching .env
    timeout_seconds = 10

The check itself (period, grace, alert channel) is configured in the service's web UI.
A URL added to ``.env`` while the bot already runs without one needs a restart; the
one-shot mode runs pick it up on their next run because they resolve it fresh each time.
"""

from __future__ import annotations

import logging
import os
import urllib.error
import urllib.request
from collections.abc import Callable

from babciobot.config import Config, _load_dotenv

log = logging.getLogger(__name__)

#: The bot's own check. Five minutes between pings, ten minutes of grace, in the service.
BOT_CHECK = "bot"

#: Prefix of the env var holding a check's ping URL: ``HEALTHCHECK_URL_BOT``.
ENV_PREFIX = "HEALTHCHECK_URL_"

_USER_AGENT = "babciobot-healthcheck"


def env_var_for(check: str) -> str:
    """Return the env var name for a check, e.g. ``flashcards`` -> ``HEALTHCHECK_URL_...``.

    Modes are lowercase; the env var is uppercase with every non-alphanumeric character
    folded to ``_``, so any mode name is a legal env var name.
    """
    key = "".join(ch if ch.isalnum() else "_" for ch in check.upper())
    return f"{ENV_PREFIX}{key}"


def resolve_url(config: Config, check: str) -> str | None:
    """Return the ping URL for one check, or None when the check is not set up.

    The process environment wins; the ``[secrets] env_path`` file is the fallback, exactly
    as for the bot token. A missing URL is the shipped state and never raises.
    """
    name = env_var_for(check)
    value = os.environ.get(name)
    if value is None:
        _load_dotenv(config.secrets.env_path)
        value = os.environ.get(name)
    return (value or "").strip() or None


def ping_url(url: str, *, timeout: float = 10.0) -> int:
    """Send one GET to a ping URL and return the HTTP status.

    Blocking (urllib, stdlib only — no client dependency for one request); callers on the
    event loop run it in a thread.

    Raises:
        urllib.error.URLError: if the service is unreachable.
        TimeoutError: if it does not answer within ``timeout`` seconds.
        OSError: on any other transport failure.
    """
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return int(response.status)


def failure_url(url: str) -> str:
    """Return the ``/fail`` endpoint for a ping URL (the service's failure signal)."""
    return url.rstrip("/") + "/fail"


class Healthcheck:
    """One check's sender: resolves the URL, pings, logs, never raises.

    ``url`` may be passed directly (tests, a caller that already resolved it); otherwise
    the first ping resolves the env var and the URL is kept for the instance's lifetime.
    """

    def __init__(
        self,
        config: Config,
        check: str = BOT_CHECK,
        *,
        url: str | None = None,
        timeout: float | None = None,
        sender: Callable[..., int] | None = None,
    ) -> None:
        """Args:
        config: Loaded config; ``[healthchecks]`` and the ``.env`` path.
        check: Which check to ping, ``"bot"`` or a mode name.
        url: A pre-resolved ping URL; ``None`` means resolve it from the environment.
        timeout: Request timeout; defaults to ``[healthchecks] timeout_seconds``.
        sender: The transport (tests pass a fake); defaults to :func:`ping_url`.
        """
        self._config = config
        self._check = check
        self._url = url
        self._resolving = url is None
        self._timeout = (
            timeout if timeout is not None else config.healthchecks.timeout_seconds
        )
        self._send = sender if sender is not None else ping_url

    @property
    def check(self) -> str:
        """The check name this sender pings."""
        return self._check

    def url(self) -> str | None:
        """Return the ping URL, resolving it from the environment once."""
        if self._resolving:
            self._url = resolve_url(self._config, self._check)
            self._resolving = False
        return self._url

    def configured(self) -> bool:
        """Say whether this check can be pinged at all (a URL is set and pings are on)."""
        return self._config.healthchecks.enabled and self.url() is not None

    def ping(self, *, failed: bool = False) -> bool:
        """Send the success or ``/fail`` ping; return True when the service accepted it.

        Never raises: an unreachable service, a timeout and a non-2xx answer are logged at
        WARNING and count as a failed ping, which the caller ignores like a missing URL.
        """
        if not self._config.healthchecks.enabled:
            log.debug("healthcheck %s: disabled in [healthchecks]; no ping", self._check)
            return False
        target = self.url()
        if target is None:
            log.debug(
                "healthcheck %s: %s not set; no ping", self._check, env_var_for(self._check)
            )
            return False
        endpoint = failure_url(target) if failed else target
        return _send_logged(self._send, endpoint, self._check, self._timeout)


def _send_logged(
    sender: Callable[..., int], endpoint: str, check: str, timeout: float
) -> bool:
    """Call the transport and turn every exception into a logged False."""
    try:
        sender(endpoint, timeout=timeout)
    except urllib.error.HTTPError as exc:
        log.warning("healthcheck %s: service answered HTTP %s; ignored", check, exc.code)
        return False
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("healthcheck %s: ping failed (%s); ignored", check, exc)
        return False
    except Exception:  # noqa: BLE001 - alerting must never break the caller
        log.exception("healthcheck %s: unexpected ping error; ignored", check)
        return False
    log.debug("healthcheck %s: ping sent", check)
    return True


def ping_for_exit_code(
    config: Config,
    check: str,
    exit_code: int,
    *,
    sender: Callable[..., int] | None = None,
) -> bool:
    """Ping a mode's check for a finished run: ``/fail`` on 1, plain ping otherwise.

    A run that skipped because the mode is disabled or a duplicate was already posted is
    not a failure, so it pings success too: the check tracks "the scheduler fired", not
    "a material went out". A dry run never reaches this function (its caller skips).
    """
    healthcheck = Healthcheck(config, check, sender=sender)
    return healthcheck.ping(failed=exit_code != 0)


__all__ = [
    "BOT_CHECK",
    "ENV_PREFIX",
    "Healthcheck",
    "env_var_for",
    "failure_url",
    "ping_for_exit_code",
    "ping_url",
    "resolve_url",
]
