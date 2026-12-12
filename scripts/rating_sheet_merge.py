"""Merge a filled human rating sheet back into the writing-samples JSONL (LAG-1199).

Alex rates the six synthetic telc e-mails in ``data/telc/rating-sheet.md`` (four criteria,
0-5 each, one table per script). This script reads that sheet, checks that every script is
rated exactly once, and writes the ``scores`` (a ``{criterion: int}`` object keyed like
``scripts/benchmark/rubric.CRITERION_KEYS``) and the ``rater`` name into
``data/telc/writing_samples.jsonl`` — which is what ``--grading-mode agreement`` requires.

``--dry-run`` prints the planned rows and writes nothing. The sheet's script texts are
ignored by the parser: only the ``Rater:`` line, the ``## <sample-id>`` headings and the
four criterion table rows matter.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SHEET = REPO_ROOT / "data" / "telc" / "rating-sheet.md"
DEFAULT_SAMPLES = REPO_ROOT / "data" / "telc" / "writing_samples.jsonl"

#: Same keys the benchmark's rubric uses for ``scores``; keep the two in lockstep.
CRITERION_KEYS = ("wykonanie_zadania", "kompozycja", "poprawnosc", "slownictwo")

_RATER_LINE = re.compile(r"^Rater:\s*(.*?)\s*$")
_SECTION = re.compile(r"^##\s+(\S+)")
_SCORE_ROW = re.compile(
    r"^\|\s*(?P<criterion>" + "|".join(CRITERION_KEYS) + r")\s*\|\s*(?P<score>.*?)\s*\|"
)


class SheetError(Exception):
    """The sheet is malformed, incomplete, or does not match the samples file."""


def parse_sheet(text: str) -> tuple[str, dict[str, dict[str, int]]]:
    """Parse the sheet into ``(rater, {sample id: {criterion: score}})``.

    The rater line must be filled in. Every ``## <id>`` section must carry all four
    criteria, each an integer 0-5.

    Raises:
        SheetError: on a missing rater, a malformed row, a duplicate, a missing or
            out-of-range score, or a section covering none of the four criteria.
    """
    rater = ""
    scores: dict[str, dict[str, int]] = {}
    current: dict[str, int] | None = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        where = f"rating sheet, line {lineno}"
        rater_match = _RATER_LINE.match(line)
        if rater_match and not rater:
            rater = rater_match.group(1)
            continue
        section = _SECTION.match(line)
        if section:
            current = scores.setdefault(section.group(1), {})
            continue
        row = _SCORE_ROW.match(line)
        if row:
            criterion = row.group("criterion")
            if current is None:
                raise SheetError(
                    f"{where}: criterion {criterion!r} appears before any script section."
                )
            if criterion in current:
                raise SheetError(
                    f"{where}: criterion {criterion!r} rated twice in one section."
                )
            raw_score = row.group("score").strip()
            if not raw_score:
                raise SheetError(
                    f"{where}: criterion {criterion!r} has no score yet. "
                    "Fill in every cell, 0-5, before merging."
                )
            try:
                value = int(raw_score)
            except ValueError as exc:
                raise SheetError(
                    f"{where}: {raw_score!r} is not a whole number for {criterion!r}."
                ) from exc
            if not 0 <= value <= 5:
                raise SheetError(
                    f"{where}: score {value} for {criterion!r} is out of range; "
                    "the sheet awards 0-5 per criterion."
                )
            current[criterion] = value

    if not rater:
        raise SheetError(
            "The sheet's ``Rater:`` line is empty. Put the rater's name there so the "
            "JSONL keeps provenance (required by --grading-mode agreement)."
        )
    for sample_id, rated in scores.items():
        missing = [key for key in CRITERION_KEYS if key not in rated]
        if missing:
            raise SheetError(
                f"'{sample_id}' is missing scores for {', '.join(missing)}. "
                "Rate all four criteria for every script."
            )
    return rater, scores


def merge(
    samples: list[dict[str, object]],
    rater: str,
    scores: dict[str, dict[str, int]],
) -> tuple[list[dict[str, object]], list[str]]:
    """Return the updated samples and the ids that changed.

    Raises:
        SheetError: if a rating references an unknown id, or a sample has no rating.
    """
    changed: list[str] = []
    for sample in samples:
        sample_id = str(sample["id"])
        if sample_id not in scores:
            raise SheetError(f"sample {sample_id!r} has no rating in the sheet.")
        rated = scores[sample_id]
        if sample.get("scores") != rated or sample.get("rater") != rater:
            sample["scores"] = rated
            sample["rater"] = rater
            changed.append(sample_id)
    unrated = sorted(set(scores) - {str(sample["id"]) for sample in samples})
    if unrated:
        raise SheetError(
            f"the sheet rates unknown sample id(s): {', '.join(unrated)}. "
            "Section headings must match the JSONL's 'id' fields."
        )
    return samples, changed


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse [--sheet PATH] [--samples PATH] [--dry-run]."""
    parser = argparse.ArgumentParser(
        prog="rating-sheet-merge",
        description="Write the filled rating sheet's scores and rater into the JSONL.",
    )
    parser.add_argument("--sheet", type=Path, default=DEFAULT_SHEET)
    parser.add_argument("--samples", type=Path, default=DEFAULT_SAMPLES)
    parser.add_argument("--dry-run", action="store_true", help="report, never write")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point: parse the sheet, merge into the JSONL, print what changed."""
    args = _parse_args(argv)
    try:
        text = args.sheet.read_text(encoding="utf-8")
        rater, scores = parse_sheet(text)
    except (OSError, SheetError) as exc:
        print(f"rating-sheet-merge: {exc}", file=sys.stderr)
        return 1
    lines = args.samples.read_text(encoding="utf-8").splitlines()
    samples = [json.loads(line) for line in lines if line.strip()]
    try:
        _, changed = merge(samples, rater, scores)
    except SheetError as exc:
        print(f"rating-sheet-merge: {exc}", file=sys.stderr)
        return 1
    totals = {
        str(sample["id"]): sum(scores[str(sample["id"])][key] for key in CRITERION_KEYS)
        for sample in samples
    }
    for sample_id in sorted(totals):
        print(f"[{sample_id}] total {totals[sample_id]}/20 — rater {rater}")

    if not changed:
        print("nothing to change: the JSONL already carries these ratings.")
        return 0
    verb = "would write" if args.dry_run else "wrote"
    print(f"{verb} scores + rater for {len(changed)} sample(s): {', '.join(sorted(changed))}")
    if args.dry_run:
        return 0
    body = "\n".join(json.dumps(sample, ensure_ascii=False) for sample in samples)
    args.samples.write_text(body + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
