"""Tests for the rating-sheet merge (LAG-1199 step 5).

The sheet is the contract between Alex's hand-filled marks and the benchmark's agreement
mode, so the parser is strict: a blank cell, an unknown id or an empty rater line must
stop the merge instead of writing half-rated data.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.rating_sheet_merge import SheetError, merge, parse_sheet

SHEET = """\
# TELC B1 writing — human rating sheet

### How to fill in

Nothing parsed here — headings that are not `## <sample id>` are ignored.

Rater: Alex (human)

---

## syn-a-strong (mock1-A)

| criterion | score (0–5) |
| --- | --- |
| wykonanie_zadania | 4 |
| kompozycja | 3 |
| poprawnosc | 2 |
| slownictwo | 3 |

## syn-a-mid (mock1-A)

| criterion | score (0–5) |
| --- | --- |
| wykonanie_zadania | 3 |
| kompozycja | 3 |
| poprawnosc | 3 |
| slownictwo | 2 |
"""

SAMPLES = [
    {"id": "syn-a-strong", "task_id": "mock1-A", "rater": "none - synthetic", "note": "n", "script": "Cześć!"},
    {"id": "syn-a-mid", "task_id": "mock1-A", "rater": "none - synthetic", "note": "n", "script": "Dzień dobry,"},
]


def test_parse_sheet_reads_rater_and_scores() -> None:
    """Four integers per section; the rater line is picked up once."""
    rater, scores = parse_sheet(SHEET)
    assert rater == "Alex (human)"
    assert scores["syn-a-strong"] == {
        "wykonanie_zadania": 4,
        "kompozycja": 3,
        "poprawnosc": 2,
        "slownictwo": 3,
    }
    assert set(scores) == {"syn-a-strong", "syn-a-mid"}


def test_a_blank_cell_stops_the_merge() -> None:
    """An unfilled cell is an error, never a silent zero."""
    with pytest.raises(SheetError, match="no score yet"):
        parse_sheet(SHEET.replace("| poprawnosc | 2 |", "| poprawnosc |  |"))


def test_an_empty_rater_line_stops_the_merge() -> None:
    """Provenance is mandatory for the agreement run, so an empty rater is refused."""
    with pytest.raises(SheetError, match="Rater"):
        parse_sheet(SHEET.replace("Rater: Alex (human)", "Rater: "))


def test_an_out_of_range_score_is_refused() -> None:
    """The sheet awards 0-5 per criterion; anything else is a slip."""
    with pytest.raises(SheetError, match="out of range"):
        parse_sheet(SHEET.replace("| kompozycja | 3 |", "| kompozycja | 6 |"))


def test_a_rating_given_twice_is_refused() -> None:
    """Duplicate rows would silently double-count in a hand-edited sheet."""
    doubled = SHEET.replace(
        "| poprawnosc | 2 |",
        "| poprawnosc | 2 |\n| poprawnosc | 4 |",
    )
    with pytest.raises(SheetError, match="rated twice"):
        parse_sheet(doubled)


def test_merge_writes_scores_and_rater_in_place() -> None:
    """The merge keeps every other field (and the order), updating only what it owns."""
    updated, changed = merge([dict(s) for s in SAMPLES], "Alex (human)", parse_sheet(SHEET)[1])
    assert changed == ["syn-a-strong", "syn-a-mid"]
    first = updated[0]
    assert first["scores"] == {"wykonanie_zadania": 4, "kompozycja": 3, "poprawnosc": 2, "slownictwo": 3}
    assert first["rater"] == "Alex (human)"
    assert first["script"] == "Cześć!" and first["note"] == "n" and first["task_id"] == "mock1-A"


def test_merge_is_idempotent() -> None:
    """Running the merge twice changes nothing the second time."""
    samples = [dict(s) for s in SAMPLES]
    updated, changed = merge([dict(s) for s in samples], "Alex (human)", parse_sheet(SHEET)[1])
    _, second_changed = merge([dict(s) for s in updated], "Alex (human)", parse_sheet(SHEET)[1])
    assert changed and second_changed == []


def test_merge_refuses_unknown_and_unrated_ids() -> None:
    """A heading that matches no sample, and a sample the sheet never rated, both fail."""
    scores = parse_sheet(SHEET)[1]
    with pytest.raises(SheetError, match="unknown sample id"):
        merge([dict(s) for s in SAMPLES], "Alex", scores | {"syn-extra": scores["syn-a-strong"]})
    with pytest.raises(SheetError, match="no rating"):
        merge([{"id": "syn-a-weak", "task_id": "mock2", "script": "x", "rater": "r"}], "Alex", scores)


def test_main_writes_the_jsonl_and_dry_run_does_not(tmp_path: Path) -> None:
    """The script is the interface Alex uses: --dry-run reports, the real run writes."""
    from scripts.rating_sheet_merge import main

    sheet = tmp_path / "rating-sheet.md"
    sheet.write_text(SHEET, encoding="utf-8")
    samples = tmp_path / "writing_samples.jsonl"
    samples.write_text(
        "\n".join(json.dumps(s, ensure_ascii=False) for s in SAMPLES) + "\n",
        encoding="utf-8",
    )

    assert main(["--sheet", str(sheet), "--samples", str(samples), "--dry-run"]) == 0
    assert "scores" not in samples.read_text(encoding="utf-8")  # dry run wrote nothing

    assert main(["--sheet", str(sheet), "--samples", str(samples)]) == 0
    rated = [json.loads(line) for line in samples.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rated[0]["rater"] == "Alex (human)"
    assert rated[0]["scores"]["poprawnosc"] == 2
