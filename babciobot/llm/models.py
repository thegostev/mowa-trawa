"""Do the models in ``config.toml`` still exist? (LAG-1219)

Ollama Cloud retires models without notice: ``deepseek-v4-flash:preview`` dropped off
``/v1/models`` while it was still in ``[models]``, and the bot only found out on the first
learner message — a coaching answer that never came. So start-up and every mode run ask
the endpoint once what it serves and compare.

Two rules shape this module:

* **The list call never crashes the caller.** A missing key, no network, a slow endpoint:
  the run is logged and the process goes on. An unknown model list is not a reason to stop
  teaching; a retired model is not a reason either, because LAG-1199 gives each job a
  fallback that only fires on a failing call.
* **It is a report, not an enforcement.** A model missing from the list is reported loudly
  and in ``/status``; nothing here replaces a model id — that is the human's call.

The comparison covers every id the config can actually send: each ``[models]`` entry, its
``[models.fallback]`` counterpart (LAG-1199) and the per-mode overrides that win over them
(``writer_model``, ``checker_model``, ``scene_model``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from openai import OpenAI

from babciobot.config import Config, get_api_key

log = logging.getLogger(__name__)

#: Mode settings that name a model instead of a ``[models]`` job (see config.example.toml).
MODE_MODEL_KEYS = ("writer_model", "checker_model", "scene_model")


@dataclass(frozen=True)
class ModelCheck:
    """What the endpoint serves versus what the config asks of it.

    Attributes:
        available: Every id ``/v1/models`` returned, sorted; ``None`` when the call
            failed — then nothing is known and no model is reported missing.
        error: One short line saying why the list is unknown, or ``None``.
        missing: Configured ids the endpoint does not serve, sorted. Empty when unknown.
    """

    available: tuple[str, ...] | None
    error: str | None
    missing: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """True when the list was fetched and every configured model is on it."""
        return self.available is not None and not self.missing

    def knows(self, model: str) -> bool | None:
        """Return True/False for one model id, or None when the list is unknown."""
        if self.available is None:
            return None
        return model in self.available

    def summary(self) -> str:
        """Return the one-line gist for logs and ``/status``."""
        if self.available is None:
            return f"model list unavailable: {self.error}"
        if not self.missing:
            return f"all {len(self.available)} served models cover config"
        return "MISSING from /v1/models: " + ", ".join(self.missing)


def configured_models(config: Config) -> dict[str, str]:
    """Return every model id the config can send, keyed by where it is set.

    Keys read like ``models.correction``, ``models.fallback.default`` or
    ``modes.flashcards.checker_model``, so a log line or a ``/status`` row names the table
    to edit when the id is gone.

    Args:
        config: Loaded config; ``modes`` already carries any group overrides.
    """
    wanted = {f"models.{job}": model for job, model in config.models.items()}
    for job, model in sorted(config.model_fallbacks.items()):
        wanted[f"models.fallback.{job}"] = model
    for name, mode in sorted(config.modes.items()):
        for key in MODE_MODEL_KEYS:
            value = mode.settings.get(key)
            if value:
                wanted[f"modes.{name}.{key}"] = str(value)
    return wanted


def model_ids(config: Config) -> tuple[str, ...]:
    """Return the distinct model ids the config can send, sorted."""
    return tuple(sorted(set(configured_models(config).values())))


def fetch_model_ids(config: Config) -> tuple[str, ...]:
    """Ask the configured endpoint which model ids it serves.

    Blocking (one HTTP call), so callers on the event loop run it in a thread.

    Args:
        config: Loaded config — base URL and key resolution come from it.

    Returns:
        The ids from ``/v1/models``, in the order the endpoint gave them.

    Raises:
        Exception: whatever the transport raised; :func:`check_models` is the caller that
            turns it into a report instead of a crash.
    """
    client = OpenAI(
        base_url=config.llm.base_url,
        api_key=get_api_key(config),
        max_retries=0,
        timeout=config.llm.timeout_seconds,
    )
    try:
        page: Any = client.models.list()
        return tuple(str(model.id) for model in page.data)
    finally:
        client.close()


def check_models(
    config: Config, *, lister: Callable[[], tuple[str, ...]] | None = None
) -> ModelCheck:
    """Compare every configured model id with what the endpoint serves.

    A failing list call is a report, never an exception: the bot keeps running on the
    config as written, and the next learner message either works or fails as loudly as
    before. Blocking; see :func:`fetch_model_ids`.

    Args:
        config: Loaded config; ``[models]`` and the mode model overrides are checked.
        lister: Injectable ``() -> tuple[str, ...]`` (tests pass a fake); defaults to
            :func:`fetch_model_ids`, which needs the network and the API key.
    """
    fetch = lister if lister is not None else (lambda: fetch_model_ids(config))
    try:
        available = tuple(str(model) for model in fetch())
    except Exception as exc:  # noqa: BLE001 - any failure here is "unknown", not fatal
        error = f"{type(exc).__name__}: {exc}"
        log.warning(
            "could not read the model list from %s (%s) — going on with the config as "
            "written; a retired model will show up on the first call",
            config.llm.base_url,
            error,
        )
        return ModelCheck(available=None, error=error)

    missing = tuple(sorted(set(model_ids(config)) - set(available)))
    result = ModelCheck(
        available=tuple(sorted(available)), error=None, missing=missing
    )
    if missing:
        log.error(
            "configured model(s) not served by %s: %s — update [models] in config.toml. "
            "The bot runs on the config as written.",
            config.llm.base_url,
            ", ".join(missing),
        )
    else:
        log.info("model check ok: %s", result.summary())
    return result


def log_model_check(config: Config, check: ModelCheck) -> None:
    """Log one line per configured job, so a missing model names its config table."""
    for where, model in sorted(configured_models(config).items()):
        known = check.knows(model)
        if known is False:
            log.error("%s = %s is MISSING from /v1/models", where, model)
        elif known is None:
            log.warning("%s = %s not verified (model list unavailable)", where, model)


__all__ = [
    "MODE_MODEL_KEYS",
    "ModelCheck",
    "check_models",
    "configured_models",
    "fetch_model_ids",
    "log_model_check",
    "model_ids",
]
