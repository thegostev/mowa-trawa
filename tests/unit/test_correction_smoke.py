"""Offline coverage for the LAG-256 correction smoke spike."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from babciobot.llm.client import AuthError, TransportError
from scripts.benchmark.prompts import build_correction_messages
from scripts.spike import correction_smoke as smoke

SENTENCE = "Wieczorem słucham polską muzykę."
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "golden_corrections_fixture.jsonl"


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


def test_run_smoke_records_a_failed_model_and_keeps_going():
    def complete_json(job, messages, schema_model, *, model=None):
        if model == "glm-5.2":
            raise AuthError("bad key")
        return SimpleNamespace(corrected="Poprawione.", explanation="ok")

    results = smoke.run_smoke(
        SimpleNamespace(complete_json=complete_json),
        [SimpleNamespace(id="glm-5.2"), SimpleNamespace(id="gemma4:31b")],
        SENTENCE,
        clock=_clock(0.0, 0.1, 0.1, 0.2),
    )

    assert [r.status for r in results] == ["error", "ok"]
    assert "AuthError: bad key" in (results[0].error or "")
    assert results[1].corrected == "Poprawione."


def test_render_table_marks_hits_and_misses():
    results = [
        smoke.SmokeResult("glm-5.2", "ok", 1234, corrected="Wieczorem słucham polskiej muzyki."),
        smoke.SmokeResult("qwen", "ok", 999, corrected="Zła odpowiedź."),
    ]

    table = smoke.render_table(results, expected="Wieczorem słucham polskiej muzyki.")

    assert "| glm-5.2 | ok | 1234 ms | hit |" in table
    assert "| qwen | ok | 999 ms | miss |" in table


def test_render_table_shows_the_error_for_a_failed_model():
    results = [smoke.SmokeResult("glm-5.2", "error", 30000, error="TransportError: timeout")]

    table = smoke.render_table(results)

    assert "| glm-5.2 | error | 30000 ms | — | TransportError: timeout |" in table


@dataclass(frozen=True)
class _Config:
    """Stand-in carrying only the field ``without_fallbacks`` rewrites."""

    model_fallbacks: dict[str, str]


def test_without_fallbacks_empties_the_table():
    config = _Config({"default": "gemma4:31b"})

    assert smoke.without_fallbacks(config).model_fallbacks == {}


def _fake_main_client(responder: Any) -> tuple[SimpleNamespace, list[str]]:
    closed: list[str] = []
    client = SimpleNamespace(
        complete_json=lambda job, messages, schema, *, model=None: responder(model),
        close=lambda: closed.append("closed"),
    )
    return client, closed


def test_main_dry_run_prints_the_plan_without_calling(monkeypatch, capsys):
    monkeypatch.setattr(smoke, "load_config", lambda path: SimpleNamespace())
    monkeypatch.setattr(smoke, "LLMClient", lambda config: pytest.fail("dry run built a client"))

    code = smoke.main(["--dry-run", "--models", "glm-5.2", "--golden", str(FIXTURE)])

    assert code == 0
    out = capsys.readouterr().out
    assert "glm-5.2" in out
    assert "no API calls" in out


def test_main_prints_the_table_and_closes_the_client(monkeypatch, capsys):
    client, closed = _fake_main_client(
        lambda model: SimpleNamespace(corrected="Słucham muzyki.", explanation="dopełniacz")
    )
    monkeypatch.setattr(smoke, "load_config", lambda path: SimpleNamespace())
    monkeypatch.setattr(smoke, "without_fallbacks", lambda config: config)
    monkeypatch.setattr(smoke, "LLMClient", lambda config: client)

    code = smoke.main(["--models", "glm-5.2", "--golden", str(FIXTURE)])

    assert code == 0
    assert closed == ["closed"]
    out = capsys.readouterr().out
    assert "| glm-5.2 | ok |" in out
    assert "hit" in out
    assert "dopełniacz" in out


def test_main_exits_nonzero_when_a_model_fails(monkeypatch):
    def responder(model):
        raise TransportError("timeout")

    client, _ = _fake_main_client(responder)
    monkeypatch.setattr(smoke, "load_config", lambda path: SimpleNamespace())
    monkeypatch.setattr(smoke, "without_fallbacks", lambda config: config)
    monkeypatch.setattr(smoke, "LLMClient", lambda config: client)

    code = smoke.main(["--models", "glm-5.2", "--golden", str(FIXTURE)])

    assert code == 1


def test_main_writes_the_json_record(monkeypatch, tmp_path):
    client, _ = _fake_main_client(
        lambda model: SimpleNamespace(corrected="Słucham muzyki.", explanation="dopełniacz")
    )
    monkeypatch.setattr(smoke, "load_config", lambda path: SimpleNamespace())
    monkeypatch.setattr(smoke, "without_fallbacks", lambda config: config)
    monkeypatch.setattr(smoke, "LLMClient", lambda config: client)
    out = tmp_path / "nested" / "smoke.json"

    code = smoke.main(["--models", "glm-5.2", "--golden", str(FIXTURE), "--out", str(out)])

    assert code == 0
    record = json.loads(out.read_text(encoding="utf-8"))
    assert record["sentence"] == "Słucham muzykę."
    assert record["expected"] == "Słucham muzyki."
    assert record["results"][0]["model"] == "glm-5.2"
    assert record["results"][0]["latency_ms"] >= 0
