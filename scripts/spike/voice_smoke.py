"""LAG-1200 spike: hand one audio file to Superwhisper's Mowa mode and report the result.

Copies the podscribe smoke test's rules (LAG-1056) into the bot's repo: one shared
``~/.superwhisper.lock``, the mode deep link, the handoff, the result wait, the consumed
sentinel and the 5% duration match. Written in Python because this Mac has no ``flock``
binary; ``fcntl.flock`` is the same ``flock(2)`` lock the meetings daemon uses.

The mode key is looked up by the mode's display name (``Mowa``), because Superwhisper
generates keys for custom modes (today it is ``custom-ANID``, not ``mowa``).

Outputs (transcripts, audio-derived data) go outside the repo and the vault, to
``~/mowa-spike`` by default. Voice is personal data: never commit it.

Usage:
    .venv/bin/python scripts/spike/voice_smoke.py <audio> [--mode KEY] [--delete]
    .venv/bin/python scripts/spike/voice_smoke.py <audio> --dry-run
"""

from __future__ import annotations

import argparse
import fcntl
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

RECORDINGS_DIR = Path.home() / "Documents/superwhisper/recordings"
MODES_DIR = Path.home() / "Documents/superwhisper/modes"
LOCK_PATH = Path.home() / ".superwhisper.lock"
DEFAULT_OUT_DIR = Path.home() / "mowa-spike"
DEFAULT_MODE_NAME = "Mowa"
FALLBACK_MODE_KEY = "mowa"
MEETING_MODE_KEY = "custom"

DURATION_TOLERANCE = 0.05
WRITE_STABILITY_POLLS = 2
POLL_SECONDS = 1.0
LOCK_TIMEOUT_SECONDS = 120
BUSY_WINDOW_SECONDS = 60
FILLERS = re.compile(r"\b(yyy|eee|yhm|no|jakby|wiesz)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Result:
    """One accepted Superwhisper recording."""

    directory: Path
    meta: dict[str, object]
    raw: str
    wall_seconds: float


def say(message: str) -> None:
    """Print one timestamped line."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


def _mode_files(modes_dir: Path) -> list[dict[str, object]]:
    """Return every readable Superwhisper mode file as a dict."""
    modes: list[dict[str, object]] = []
    for path in sorted(modes_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            modes.append(data)
    return modes


def find_mode_key(modes_dir: Path, name: str) -> str:
    """Return the key of the mode whose display name matches ``name``.

    Falls back to the lower-cased name so a hand-written key still works.
    """
    for data in _mode_files(modes_dir):
        if str(data.get("name", "")).casefold() == name.casefold():
            return str(data.get("key") or name.casefold())
    return name.casefold()


def mode_has_ai(modes_dir: Path, mode_key: str) -> bool:
    """Whether the mode runs a language-model pass after transcription."""
    for data in _mode_files(modes_dir):
        if str(data.get("key")) == mode_key:
            return bool(data.get("languageModelID"))
    return False


def count_fillers(text: str) -> int:
    """Count Polish hesitation tokens in a transcript."""
    return len(FILLERS.findall(text))


def audio_duration_seconds(path: Path) -> float:
    """Read a WAV's duration with ``afinfo``.

    Raises:
        RuntimeError: if afinfo reports no duration.
    """
    output = subprocess.run(
        ["afinfo", str(path)], capture_output=True, text=True, check=True
    ).stdout
    for line in output.splitlines():
        if "estimated duration:" in line:
            return float(line.split("estimated duration:")[1].split()[0])
    raise RuntimeError(f"afinfo reported no duration for {path}")


def to_wav(source: Path, target: Path) -> None:
    """Convert any audio file to 16 kHz mono WAV, which afinfo can measure."""
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-ac",
            "1",
            "-ar",
            "16000",
            str(target),
        ],
        check=True,
    )


def recent_stub(recordings_dir: Path, window: int) -> Path | None:
    """Return a recording dir created in the last ``window`` seconds without meta.json."""
    cutoff = time.time() - window
    for directory in recordings_dir.iterdir() if recordings_dir.exists() else ():
        if not directory.is_dir() or directory.stat().st_mtime < cutoff:
            continue
        if not (directory / "meta.json").exists():
            return directory
    return None


def acquire_lock(timeout: int) -> object | None:
    """Take the shared Superwhisper flock; return the held handle, or None on timeout."""
    handle = open(LOCK_PATH, "a+")  # noqa: SIM115 - held for the whole run
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            if time.monotonic() >= deadline:
                handle.close()
                return None
            time.sleep(1.0)


def wait_for_result(
    recordings_dir: Path,
    *,
    start: float,
    timeout: float,
    target_duration: float,
    require_llm: bool,
) -> Result | None:
    """Wait for a new, complete recording whose duration matches the input."""
    deadline = start + timeout
    last_signature: tuple[str, int, float] | None = None
    stable = 0
    while time.time() < deadline:
        candidates = sorted(
            (
                directory
                for directory in recordings_dir.iterdir()
                if directory.is_dir()
                and directory.stat().st_mtime >= start - 2
                and (directory / "meta.json").exists()
            ),
            key=lambda directory: directory.stat().st_mtime,
        )
        for directory in candidates:
            try:
                meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            raw = str(meta.get("rawResult") or meta.get("result") or "")
            duration_ms = meta.get("duration")
            if not raw or not meta.get("processingTime"):
                continue
            if require_llm and not meta.get("llmResult"):
                continue
            if (
                isinstance(duration_ms, (int, float))
                and target_duration > 0
                and abs(duration_ms / 1000 - target_duration)
                > target_duration * DURATION_TOLERANCE
            ):
                continue
            signature = (
                directory.name,
                len(raw),
                (directory / "meta.json").stat().st_mtime,
            )
            stable = stable + 1 if signature == last_signature else 1
            last_signature = signature
            if stable >= WRITE_STABILITY_POLLS:
                return Result(
                    directory=directory,
                    meta=meta,
                    raw=raw,
                    wall_seconds=time.time() - start,
                )
        time.sleep(POLL_SECONDS)
    return None


def report(result: Result, out_dir: Path) -> None:
    """Print and save one accepted result; never send audio or text anywhere."""
    meta = result.meta
    segments = meta.get("segments")
    segment_count = len(segments) if isinstance(segments, list) else 0
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "transcript.txt").write_text(result.raw, encoding="utf-8")
    (out_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    fillers = count_fillers(result.raw)
    summary = [
        f"dir={result.directory.name}",
        f"wall={result.wall_seconds:.0f}s",
        f"duration_ms={meta.get('duration')}",
        f"processingTime={meta.get('processingTime')}",
        f"llmTime={meta.get('languageModelProcessingTime')}",
        f"languageSelected={meta.get('languageSelected')}",
        f"modelName={meta.get('modelName')}",
        f"raw_chars={len(result.raw)}",
        f"segments={segment_count}",
        f"llmResult={'yes' if meta.get('llmResult') else 'no'}",
        f"fillers={fillers}",
    ]
    (out_dir / "summary.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    (result.directory / ".pipeline-consumed").write_text(
        "mowa-voice-smoke\n", encoding="utf-8"
    )
    for line in summary:
        say(line)
    say(f"outputs: {out_dir}")


def open_target(target: str, *, app: str | None = None) -> None:
    """Hand a file or URL to macOS ``open``, optionally with an app."""
    command = ["open", "-a", app, target] if app else ["open", target]
    subprocess.run(command, check=True)


def start_superwhisper() -> None:
    """Launch Superwhisper without handing it any file."""
    subprocess.run(["open", "-a", "Superwhisper"], check=True)


def main(argv: list[str] | None = None) -> int:
    """Run one spike handoff and print the measured result."""
    parser = argparse.ArgumentParser(
        prog="voice_smoke.py",
        description="Spike: Superwhisper Mowa transcription stats for one audio file.",
    )
    parser.add_argument("audio", type=Path, help="audio file (OGG, M4A, WAV, ...)")
    parser.add_argument(
        "--mode", help="Superwhisper mode key; default: the mode named Mowa"
    )
    parser.add_argument(
        "--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="where transcripts go"
    )
    parser.add_argument("--timeout", type=float, default=300.0, help="wait seconds")
    parser.add_argument("--delete", action="store_true", help="delete the recording dir")
    parser.add_argument("--keep-mode", action="store_true", help="do not restore `custom`")
    parser.add_argument("--dry-run", action="store_true", help="print steps, hand off nothing")
    args = parser.parse_args(argv)

    if not args.audio.is_file():
        print(f"voice_smoke: no such audio file: {args.audio}", file=sys.stderr)
        return 2
    mode = args.mode or find_mode_key(MODES_DIR, DEFAULT_MODE_NAME)
    require_llm = mode_has_ai(MODES_DIR, mode)
    stamp = datetime.now().strftime("%y%m%d-%H%M%S")
    out_dir = args.out_dir / stamp
    wav = out_dir / "input.wav"

    say(f"audio={args.audio} mode={mode} out={out_dir}")
    if args.dry_run:
        say(f"dry-run: would convert to {wav} and hand it to Superwhisper mode={mode}")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    if not RECORDINGS_DIR.exists():
        print(f"voice_smoke: no recordings dir {RECORDINGS_DIR}", file=sys.stderr)
        return 1
    to_wav(args.audio, wav)
    duration = audio_duration_seconds(wav)
    say(f"wav={wav} duration={duration:.1f}s")

    stub = recent_stub(RECORDINGS_DIR, BUSY_WINDOW_SECONDS)
    if stub is not None:
        print(
            f"voice_smoke: Superwhisper looks busy (empty dir {stub.name}); "
            "wait until it is idle.",
            file=sys.stderr,
        )
        return 1
    lock = acquire_lock(LOCK_TIMEOUT_SECONDS)
    if lock is None:
        print("voice_smoke: Superwhisper lock busy for the whole timeout", file=sys.stderr)
        return 1

    if subprocess.run(["pgrep", "-x", "superwhisper"], capture_output=True).returncode:
        say("starting Superwhisper")
        start_superwhisper()
        time.sleep(5)

    start = time.time()
    try:
        open_target(f"superwhisper://mode?key={mode}")
        time.sleep(1)
        open_target(str(wav), app="Superwhisper")
        say(f"handed off; waiting up to {args.timeout:.0f}s")
        result = wait_for_result(
            RECORDINGS_DIR,
            start=start,
            timeout=args.timeout,
            target_duration=duration,
            require_llm=require_llm,
        )
        if result is None:
            print("voice_smoke: TIMEOUT, no complete recording appeared", file=sys.stderr)
            return 2
        report(result, out_dir)
        if args.delete:
            shutil.rmtree(result.directory)
            say(f"deleted {result.directory}")
        return 0
    finally:
        if not args.keep_mode:
            open_target(f"superwhisper://mode?key={MEETING_MODE_KEY}")


if __name__ == "__main__":
    raise SystemExit(main())
