"""The contract every learning mode implements, plus the mode registry.

A mode is one learning activity (flashcards, picture, presentation, template) started by
an outside scheduler; see ``docs/adr/0001-modes-run-from-an-outside-scheduler.md``. This
module deliberately imports nothing above ``config``: modes build material, the runner in
``babciobot.cli.run_mode`` owns storing, posting and exit codes. A mode that produces no
training material (the heartbeat) sets ``produces_material = False`` and returns a
:class:`ReportDraft`, which the runner posts without storing a row.

Two stand-ins keep the entry point working before the real layers land:

* :class:`MaterialDraft` is the minimal material shape. When ``babciobot.materials.MaterialDraft``
  arrives (LAG-1168), import that type here instead and keep the field names aligned.
* :class:`VolatileMaterialStore` and :class:`PrintPoster` are in-process placeholders.
  ``babciobot.materials`` supplies the repository and ``babciobot.delivery`` the real
  poster; the runner only needs the protocols below.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from babciobot.config import Config
from babciobot.materials.models import Material, Talk


class Clock(Protocol):
    """Anything that can say what time it is in UTC."""

    def now(self) -> datetime:
        """Return the current instant as a timezone-aware UTC datetime."""


class SystemClock:
    """The real clock used by mode runs."""

    def now(self) -> datetime:
        """Return the current instant from the operating system, in UTC."""
        return datetime.now(UTC)


@dataclass(frozen=True)
class Part:
    """One message of a material that delivery posts as a series of messages.

    ``hidden`` lists fragments of ``text`` that delivery hides behind Telegram spoilers.
    A material with several parts is posted one message per part, so a tap reveals only
    that part's spoiler (LAG-1214).
    """

    text: str
    hidden: tuple[str, ...] = ()


@dataclass(frozen=True)
class MaterialDraft:
    """One run's training material, in the minimal shape the runner needs.

    This is the stand-in for ``babciobot.materials.MaterialDraft`` (LAG-1168): keep ``mode``,
    ``text`` and ``answer_key`` when the real dataclass lands, or map them one-for-one.

    ``hidden`` lists fragments of ``text`` that delivery hides behind Telegram spoilers
    (flashcards put the Polish translation there). ``elements`` lists the material's
    individual items, so a mode can refuse to repeat one it published before. ``parts``,
    when not empty, is what delivery posts: one message per part. ``text`` stays the full
    one-message rendering for storage, ``elements`` and the coach brief.

    ``photo``, when set, is raw image bytes delivery posts as a photo with ``text`` as
    the caption (picture mode, LAG-1177). It is not persisted: the answer key carries
    everything the coach needs later.
    """

    mode: str
    text: str
    answer_key: str | None = None
    hidden: tuple[str, ...] = ()
    elements: tuple[str, ...] = ()
    parts: tuple[Part, ...] = ()
    photo: bytes | None = None


@dataclass(frozen=True)
class ReportDraft:
    """One run's short group message for a mode that produces no training material.

    The heartbeat is the first such mode (CONTEXT.md): it reports liveness instead of
    material, so the runner posts this text and stores nothing.
    """

    text: str


@dataclass(frozen=True)
class ModeContext:
    """Everything ``Mode.build`` may read: config, an injectable clock, the repo root.

    ``dry_run`` lets a mode skip a side effect whose only purpose is the real post (the
    picture mode never buys an image for a preview); the LLM calls modes already make in
    a dry run stay, because the preview needs their output.

    ``group_slug`` is the ``[groups.<slug>]`` key the run posts for, so a mode can keep
    per-group state (the picture folder source never repeats a picture in one group).
    """

    config: Config
    clock: Clock
    repo_root: Path
    dry_run: bool = False
    group_slug: str = ""


class Mode(Protocol):
    """One learning activity. ``build`` is pure; the runner performs all side effects.

    ``produces_material`` lets the runner pick the one path without naming a mode: most
    modes return a :class:`MaterialDraft` (stored, then posted with its id); a mode that
    sets it to False returns a :class:`ReportDraft` (posted as-is, nothing stored).
    """

    name: str
    produces_material: bool

    def build(self, ctx: ModeContext) -> MaterialDraft | ReportDraft:
        """Produce this run's material or report. Must not send anything."""

    def on_reply(self, talk: Talk, material: Material, text: str) -> str | None:
        """Answer a talk message without the LLM, or return None to defer (ADR 0002)."""

    def coach_brief(self, material: Material) -> str:
        """Say how this stored material and its answer key are shown to the coach."""


class MaterialStore(Protocol):
    """Where a run's material is persisted before delivery."""

    def save(self, material: MaterialDraft) -> int:
        """Persist the material and return its id (the Work button needs it)."""

    def mark_posted(self, material_id: int) -> None:
        """Record that delivery succeeded, so a retry does not double-post."""


class Poster(Protocol):
    """Delivery: one material, a report, plus the short notice a failed run tries to send."""

    def post(self, material: MaterialDraft, material_id: int) -> None:
        """Send the material to the group."""

    def post_report(self, report: ReportDraft) -> None:
        """Send a mode's short report to the group (no material, no Work button)."""

    def post_error(self, message: str) -> None:
        """Send a short failure line to the group, where possible."""


def timestamp() -> str:
    """Return the UTC timestamp every mode-run print line starts with."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class VolatileMaterialStore:
    """In-process placeholder repository; replaced by ``babciobot.materials`` (LAG-1168)."""

    def __init__(self) -> None:
        self._materials: dict[int, MaterialDraft] = {}
        self._posted: set[int] = set()

    def save(self, material: MaterialDraft) -> int:
        """Store the material in memory and return the next numeric id."""
        material_id = len(self._materials) + 1
        self._materials[material_id] = material
        return material_id

    def mark_posted(self, material_id: int) -> None:
        """Record the id as posted.

        Raises:
            KeyError: if the id was never saved, which is a runner bug.
        """
        if material_id not in self._materials:
            raise KeyError(f"Cannot mark unknown material_id={material_id} as posted.")
        self._posted.add(material_id)

    def is_posted(self, material_id: int) -> bool:
        """Return True if this process has marked the id as posted."""
        return material_id in self._posted


class PrintPoster:
    """In-process placeholder delivery; never touches Telegram."""

    def post(self, material: MaterialDraft, material_id: int) -> None:
        """Print the material the real poster will send once delivery lands."""
        print(
            f"[{timestamp()}] post material_id={material_id} mode={material.mode}: "
            f"{material.text}",
            flush=True,
        )

    def post_error(self, message: str) -> None:
        """Print the failure line the real poster will send to the group."""
        print(f"[{timestamp()}] GROUP ALERT {message}", flush=True)

    def post_report(self, report: ReportDraft) -> None:
        """Print the report the real poster will send to the group."""
        print(f"[{timestamp()}] GROUP REPORT {report.text}", flush=True)


class UnknownModeError(LookupError):
    """Raised when the scheduler names a mode that is not registered."""

    def __init__(self, name: str, available: tuple[str, ...]) -> None:
        names = ", ".join(available) or "(none)"
        super().__init__(f"Unknown mode {name!r}. Known modes: {names}.")
        self.name = name
        self.available = available


_REGISTRY: dict[str, Mode] = {}


def register(mode: Mode) -> None:
    """Add a mode to the process-wide registry, replacing any mode of the same name."""
    _REGISTRY[mode.name] = mode


def available_modes() -> tuple[str, ...]:
    """Return the registered mode names, sorted, for errors and --help output."""
    return tuple(sorted(_REGISTRY))


def get_mode(name: str) -> Mode:
    """Return the registered mode called ``name``.

    Raises:
        UnknownModeError: if no mode has that name, listing the names that do.
    """
    try:
        return _REGISTRY[name]
    except KeyError:
        raise UnknownModeError(name, available_modes()) from None
