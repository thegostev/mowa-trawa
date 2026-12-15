"""LAG-256 spike: one Polish correction round-trip through each shortlisted model."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

# Run as `python scripts/spike/correction_smoke.py`: repo root on sys.path.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from babciobot.llm.client import LLMClient, LlmClientError
from babciobot.llm.schemas import Correction
from scripts.benchmark.prompts import build_correction_messages
from scripts.benchmark.runner import ModelSpec

#: Written to ``llm_calls``, separate from the bot's and the benchmark's traffic.
JOB_NAME = "smoke:correction"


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
