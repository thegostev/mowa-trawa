"""Offline tests for the configured-model check (LAG-1219).

Every test injects a fake model list, so none of them needs the network or an API key:
Ollama Cloud retires models without notice and the bot must notice at start-up, not on
the first learner message. The three cases the issue names are all here: every model
present, one model gone, and the list call itself failing.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from babciobot.bot.app import log_models
from babciobot.bot.status import collect_status
from babciobot.config import Config, ModeConfig
from babciobot.llm import ModelCheck, check_models, configured_models
from babciobot.llm.models import log_model_check


def _serving(*models: str):
    """Return a fake lister that serves exactly ``models``."""

    def lister() -> tuple[str, ...]:
        return tuple(models)

    return lister


def _broken(*_: object):
    """Return a fake lister whose call fails, as an unreachable endpoint would."""

    def lister() -> tuple[str, ...]:
        raise ConnectionError("endpoint unreachable")

    return lister


# --------------------------------------------------------------- configured models


def test_configured_models_names_the_config_table_for_each_id(tmp_config: Config) -> None:
    """Each id is keyed by where it is set, so a missing one names the line to edit."""
    wanted = configured_models(tmp_config)
    assert wanted == {"models.correction": "fake-model", "models.grading": "fake-grader"}


def test_mode_model_overrides_are_checked_too(tmp_config: Config) -> None:
    """A model set only in ``[modes.x]`` (writer_model etc.) is still sent — check it."""
    config = replace(
        tmp_config,
        modes={
            "flashcards": ModeConfig(
                settings={"writer_model": "fake-writer", "checker_model": "fake-checker"}
            ),
            "picture": ModeConfig(settings={"scene_model": "fake-scene"}),
            "heartbeat": ModeConfig(settings={"unrelated": "not-a-model"}),
        },
    )
    wanted = configured_models(config)
    assert wanted["modes.flashcards.writer_model"] == "fake-writer"
    assert wanted["modes.flashcards.checker_model"] == "fake-checker"
    assert wanted["modes.picture.scene_model"] == "fake-scene"
    assert "not-a-model" not in wanted.values()


# ------------------------------------------------------------------- the check itself


def test_all_models_present_is_ok(tmp_config: Config) -> None:
    """Every configured model is on the list: nothing is missing."""
    check = check_models(tmp_config, lister=_serving("fake-model", "fake-grader", "other"))

    assert check.ok
    assert check.missing == ()
    assert check.knows("fake-model") is True
    assert check.available == ("fake-grader", "fake-model", "other")  # sorted
    assert "cover config" in check.summary()


def test_one_missing_model_is_reported(tmp_config: Config) -> None:
    """A retired model id is named, and the check is not ok."""
    check = check_models(tmp_config, lister=_serving("fake-model"))

    assert not check.ok
    assert check.missing == ("fake-grader",)
    assert check.knows("fake-grader") is False
    assert "MISSING" in check.summary() and "fake-grader" in check.summary()


def test_the_same_missing_model_in_two_jobs_is_named_once(tmp_config: Config) -> None:
    """``missing`` holds model ids, not config rows: one id, one entry."""
    config = replace(tmp_config, models={"correction": "gone", "grading": "gone"})
    check = check_models(config, lister=_serving("kept"))

    assert check.missing == ("gone",)


def test_list_call_failure_is_reported_and_never_raised(tmp_config: Config) -> None:
    """An unreachable endpoint is unknown, not a crash and not "all missing"."""
    check = check_models(tmp_config, lister=_broken())

    assert check.available is None
    assert check.missing == ()
    assert check.error is not None and "endpoint unreachable" in check.error
    assert check.knows("fake-model") is None
    assert not check.ok  # nothing was verified
    assert "unavailable" in check.summary()


def test_list_call_failure_does_not_stop_start_up(tmp_config: Config, caplog) -> None:
    """The bot logs the failure and goes on: teaching is not blocked by a probe."""
    with caplog.at_level(logging.WARNING):
        log_models(tmp_config, lister=_broken())

    assert "could not read the model list" in caplog.text
    assert "not verified" in caplog.text


def test_start_up_logs_a_missing_model_loudly(tmp_config: Config, caplog) -> None:
    """The loud line names the job and the config table, at ERROR level (not a warning)."""
    with caplog.at_level(logging.WARNING):
        log_models(tmp_config, lister=_serving("fake-model"))

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert any("models.grading = fake-grader is MISSING" in r.getMessage() for r in errors)


def test_start_up_logs_every_model_on_the_list(tmp_config: Config, caplog) -> None:
    """When all is well, the start-up log is one INFO line and no warning."""
    with caplog.at_level(logging.WARNING):
        log_models(tmp_config, lister=_serving("fake-model", "fake-grader"))

    assert caplog.records == []


# ------------------------------------------------------------------------- /status


def _status_text(config: Config, lister) -> str:
    """Render ``/status`` for ``config`` against a fake model list."""
    report = collect_status(config, started_at=datetime.now(tz=UTC), lister=lister)
    return report.as_text()


def test_status_shows_each_job_and_that_it_is_on_the_list(configured_config: Config) -> None:
    """A configured deployment sees every job, its model, and ``ok``."""
    text = _status_text(configured_config, _serving("fake-model", "fake-grader"))

    assert "models: all 2 served models cover config" in text
    assert "models.correction=fake-model [ok]" in text
    assert "models.grading=fake-grader [ok]" in text
    assert "MISSING" not in text


def test_status_shows_a_made_up_model_as_missing(configured_config: Config) -> None:
    """The issue's done-when: a made-up id is visible as MISSING in /status."""
    text = _status_text(configured_config, _serving("fake-model"))

    assert "models.grading=fake-grader [MISSING]" in text
    assert "models.correction=fake-model [ok]" in text
    assert "MISSING from /v1/models: fake-grader" in text


def test_status_missing_rows_are_shown_first(configured_config: Config) -> None:
    """The problem sits at the top of the model block, not buried under the good rows."""
    text = _status_text(configured_config, _serving("fake-model"))

    assert text.index("[MISSING]") < text.index("[ok]")


def test_status_says_not_verified_when_the_list_call_fails(
    configured_config: Config,
) -> None:
    """Unknown is not the same as missing: /status says so instead of guessing."""
    text = _status_text(configured_config, _broken())

    assert "model list unavailable" in text
    assert "[not verified]" in text
    assert "MISSING" not in text


def test_status_still_hides_model_ids_in_bootstrap_mode(tmp_config: Config) -> None:
    """Bootstrap mode answers anyone, so the model block stays redacted (T-03)."""
    text = _status_text(tmp_config, _serving("fake-model"))

    assert "fake-model" not in text
    assert "hidden until [chats] is set" in text


def test_status_model_block_with_no_models(configured_config: Config) -> None:
    """A config with no ``[models]`` at all renders cleanly instead of an empty block."""
    config = replace(configured_config, models={})
    text = _status_text(config, _serving())

    assert "(none configured)" in text


@pytest.mark.parametrize("lister", [_serving("fake-model", "fake-grader"), _broken()])
def test_collect_status_never_raises_on_the_model_check(
    configured_config: Config, lister
) -> None:
    """``/status`` must answer whatever the endpoint does."""
    report = collect_status(
        configured_config, started_at=datetime.now(tz=UTC), lister=lister
    )

    assert isinstance(report.model_check, ModelCheck)


def test_fallback_ids_are_checked_too(tmp_config: Config) -> None:
    """A fallback the endpoint does not serve is missing exactly like a primary (LAG-1199)."""
    config = replace(tmp_config, model_fallbacks={"correction": "fallback-model"})
    wanted = configured_models(config)
    assert wanted["models.fallback.correction"] == "fallback-model"

    check = check_models(config, lister=_serving("fake-model", "fake-grader"))
    assert not check.ok
    assert check.missing == ("fallback-model",)


def test_a_served_fallback_keeps_the_check_ok(tmp_config: Config) -> None:
    """Primaries and fallbacks both served: the check is ok and names no missing id."""
    config = replace(
        tmp_config,
        model_fallbacks={"correction": "fake-fallback", "grading": "fake-fallback"},
    )
    check = check_models(
        config, lister=_serving("fake-model", "fake-grader", "fake-fallback")
    )
    assert check.ok
    assert check.missing == ()
    assert check.knows("fake-fallback") is True


def test_startup_logs_a_missing_fallback_by_its_config_line(tmp_config: Config, caplog) -> None:
    """The loud start-up line points at ``models.fallback.<job>``, not just the id."""
    config = replace(tmp_config, model_fallbacks={"correction": "fallback-model"})
    with caplog.at_level(logging.WARNING):
        log_model_check(config, check_models(config, lister=_serving("fake-model", "fake-grader")))
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any("models.fallback.correction = fallback-model is MISSING" in line for line in errors)
