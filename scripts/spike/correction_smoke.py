"""LAG-256 spike: one Polish correction round-trip through each shortlisted model.

Sends one sentence with the production correction prompt (``scripts/correct.py``) to
every shortlisted model, prints each answer next to its latency, and marks whether it
matches the golden set's verified correction. Latency is the point: a daily session has
a 15-minute budget, so a model that answers in 20 s is not a per-message option.

Model ids come from ``scripts/benchmark/data/models.toml``. The ticket's ``:cloud``
website tags do not resolve on the OpenAI-compatible endpoint; ``python -m
scripts.benchmark --list-models`` shows what the endpoint actually serves. The job's
fallback model is switched off for the run, so a dead shortlisted model shows as an
error instead of being silently answered by gemma4:31b.

Every attempt also lands in the ``llm_calls`` log under job ``smoke:correction``:

    SELECT model, status, latency_ms FROM llm_calls
    WHERE job = 'smoke:correction' ORDER BY id;

Usage:
    .venv/bin/python scripts/spike/correction_smoke.py --dry-run
    .venv/bin/python scripts/spike/correction_smoke.py
    .venv/bin/python scripts/spike/correction_smoke.py --models glm-5.2 gemma4:31b
    .venv/bin/python scripts/spike/correction_smoke.py --sentence "Ja jest w domu" \\
        --out ~/correction-smoke.json
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# Run as `python scripts/spike/correction_smoke.py`: repo root on sys.path.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from babciobot.config import Config, ConfigError, load_config
from babciobot.llm.client import LLMClient, LlmClientError
from babciobot.llm.schemas import Correction
from scripts.benchmark.golden import GoldenSetError, load_golden_set, normalise
from scripts.benchmark.prompts import build_correction_messages
from scripts.benchmark.runner import BenchmarkError, ModelSpec, load_models, resolve_models

#: Written to ``llm_calls``, separate from the bot's and the benchmark's traffic.
JOB_NAME = "smoke:correction"

DEFAULT_GOLDEN = Path("data/golden/corrections.jsonl")


@dataclass(frozen=True)
class SmokeResult:
    """One model's single correction round-trip."""

    model: str
    status: str
    latency_ms: int
    corrected: str | None = None
    explanation: str | None = None
    error: str | None = None


def run_smoke(
    client: LLMClient,
    models: Sequence[ModelSpec],
    sentence: str,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> list[SmokeResult]:
    """Send one sentence to every model in turn and time each answer.

    Uses the production correction prompt through ``LLMClient``, so the latency is what
    a learner would feel, retries included. A failing model is recorded and the next one
    still runs.
    """
    messages = build_correction_messages(sentence)
    results: list[SmokeResult] = []
    for model in models:
        started = clock()
        try:
            answer = client.complete_json(JOB_NAME, messages, Correction, model=model.id)
        except LlmClientError as exc:
            latency_ms = int((clock() - started) * 1000)
            results.append(
                SmokeResult(
                    model.id,
                    "error",
                    latency_ms,
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
        else:
            latency_ms = int((clock() - started) * 1000)
            results.append(
                SmokeResult(
                    model.id,
                    "ok",
                    latency_ms,
                    corrected=answer.corrected,
                    explanation=answer.explanation,
                )
            )
    return results


def _match(result: SmokeResult, expected: str | None, alternatives: Sequence[str]) -> str:
    """Return ``hit``/``miss`` against the golden answer, or ``—`` to compare by eye."""
    if expected is None or result.corrected is None:
        return "—"
    answers = {normalise(expected), *(normalise(answer) for answer in alternatives)}
    return "hit" if normalise(result.corrected) in answers else "miss"


def _cell(result: SmokeResult) -> str:
    """Put the corrected sentence, or the error, in one table cell."""
    text = result.corrected if result.corrected is not None else (result.error or "")
    return text.replace("|", "\\|").replace("\n", " ")


def render_table(
    results: Sequence[SmokeResult],
    *,
    expected: str | None = None,
    alternatives: Sequence[str] = (),
) -> str:
    """Render the answers as a table: model, status, latency, match, corrected."""
    lines = [
        "| model | status | latency | match | corrected |",
        "| --- | --- | --- | --- | --- |",
    ]
    for result in results:
        match = _match(result, expected, alternatives)
        lines.append(
            f"| {result.model} | {result.status} | {result.latency_ms} ms | {match} "
            f"| {_cell(result)} |"
        )
    return "\n".join(lines)


def say(message: str) -> None:
    """Print one timestamped line."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


def without_fallbacks(config: Config) -> Config:
    """Return ``config`` with ``[models.fallback]`` emptied, so no model is masked."""
    return dataclasses.replace(config, model_fallbacks={})


def write_output(
    path: Path,
    sentence: str,
    expected: str | None,
    results: Sequence[SmokeResult],
) -> None:
    """Write the run as one JSON document for the ticket's record."""
    payload = {
        "recorded_at": datetime.now(UTC).isoformat(),
        "job": JOB_NAME,
        "sentence": sentence,
        "expected": expected,
        "results": [dataclasses.asdict(result) for result in results],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="correction_smoke.py",
        description="LAG-256: one Polish correction through each shortlisted model.",
    )
    parser.add_argument(
        "--models", nargs="+", default=None, help="Model ids (default: the shortlist defaults)."
    )
    parser.add_argument("--models-file", type=Path, default=None, help="Alternative shortlist TOML.")
    parser.add_argument(
        "--sentence", default=None, help="Sentence to correct (default: the first golden record)."
    )
    parser.add_argument(
        "--golden", type=Path, default=DEFAULT_GOLDEN, help="Golden set for the default sentence."
    )
    parser.add_argument("--config", default="config.toml", help="Path to config.toml.")
    parser.add_argument("--out", type=Path, default=None, help="Write the run as JSON here.")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan; make no API calls.")
    return parser


def _golden_sentence(args: argparse.Namespace) -> tuple[str, str | None, list[str]]:
    """Return the sentence to correct, its verified answer, and accepted alternatives."""
    if args.sentence is not None:
        return str(args.sentence), None, []
    record = load_golden_set(args.golden, limit=1)[0]
    return record.input, record.corrected, list(record.acceptable_alternatives)


def _report_latencies(results: Sequence[SmokeResult]) -> tuple[int, int]:
    """Print the latency summary; return ``(answered, total)``."""
    ok = [result for result in results if result.status == "ok"]
    if ok:
        latencies = [result.latency_ms for result in ok]
        say(
            f"ok {len(ok)}/{len(results)}; p50 {statistics.median(latencies):.0f} ms; "
            f"slowest {max(latencies)} ms"
        )
    return len(ok), len(results)


def main(argv: list[str] | None = None) -> int:
    """Run the smoke test; returns 0 when every model answered, 1 on a failed model, 2 on bad setup."""
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        models = resolve_models(args.models, load_models(args.models_file))
        sentence, expected, alternatives = _golden_sentence(args)
    except (ConfigError, BenchmarkError, GoldenSetError) as exc:
        print(f"correction_smoke: {exc}", file=sys.stderr)
        return 2

    say(f"models   : {', '.join(model.id for model in models)}")
    say(f"sentence : {sentence}")
    if expected is not None:
        say(f"expected : {expected}")
    if args.dry_run:
        say("dry run: no API calls made, nothing spent.")
        return 0

    client = LLMClient(without_fallbacks(config))
    try:
        results = run_smoke(client, models, sentence)
    finally:
        client.close()

    print()
    print(render_table(results, expected=expected, alternatives=alternatives))
    print()
    for result in results:
        if result.explanation:
            say(f"{result.model}: {result.explanation}")
    answered, total = _report_latencies(results)
    if args.out is not None:
        write_output(args.out, sentence, expected, results)
        say(f"written: {args.out}")
    return 0 if answered == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
