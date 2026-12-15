"""Offline coverage for the LAG-256 correction smoke spike."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from scripts.benchmark.prompts import build_correction_messages
from scripts.spike import correction_smoke as smoke

SENTENCE = "Wieczorem słucham polską muzykę."


def _clock(*ticks: float) -> Any:
    values = iter(ticks)
    return lambda: next(values)


def test_run_smoke_times_one_production_call_per_model():
    calls: list[tuple[str, list[dict[str, str]], str | None]] = []

    def complete_json(job, messages, schema_model, *, model=None):
        calls.append((job, messages, model))
        return SimpleNamespace(corrected="Poprawione.", explanation=f"note for {model}")

    results = smoke.run_smoke(
        SimpleNamespace(complete_json=complete_json),
        [SimpleNamespace(id="glm-5.2"), SimpleNamespace(id="gemma4:31b")],
        SENTENCE,
        clock=_clock(100.0, 100.25, 100.25, 101.0),
    )

    assert [(r.model, r.status, r.latency_ms) for r in results] == [
        ("glm-5.2", "ok", 250),
        ("gemma4:31b", "ok", 750),
    ]
    assert results[0].corrected == "Poprawione."
    assert results[0].explanation == "note for glm-5.2"
    assert [call[0] for call in calls] == [smoke.JOB_NAME, smoke.JOB_NAME]
    assert [call[2] for call in calls] == ["glm-5.2", "gemma4:31b"]
    assert calls[0][1] == build_correction_messages(SENTENCE)
