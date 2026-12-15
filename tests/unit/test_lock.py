"""Guards for the committed dependency lock and the ranges in ``pyproject.toml``.

``requirements.lock`` records the working set of 2026-12-16 exactly, so a reinstall can
reproduce it. ``pyproject.toml`` keeps the loose lower bounds but gains an upper bound on
the next major, so an unattended install cannot jump a major version. These tests read
both files: the lock must be nothing but exact ``name==version`` pins, it must cover every
runtime dependency, and every runtime range must name an upper bound.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"
LOCK = ROOT / "requirements.lock"

_EXACT_PIN = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[A-Za-z0-9][A-Za-z0-9.+!_-]*)$")
_NAME_END = re.compile(r"[<>=!~\[;\s]")


def _normalise(name: str) -> str:
    """Return the PEP 503 normalised form of a distribution name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _runtime_requirements() -> list[str]:
    """Return the runtime dependency specs from ``pyproject.toml``."""
    with PYPROJECT.open("rb") as handle:
        project = tomllib.load(handle)["project"]
    return list(project["dependencies"])


def _lock_pins() -> dict[str, str]:
    """Return ``{normalised name: version}`` for every non-comment lock line."""
    pins: dict[str, str] = {}
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _EXACT_PIN.match(line)
        assert match is not None, f"lock line is not an exact name==version pin: {line!r}"
        pins[_normalise(match["name"])] = match["version"]
    return pins


def _requirement_name(spec: str) -> str:
    """Return the normalised distribution name from a requirement spec."""
    return _normalise(_NAME_END.split(spec, maxsplit=1)[0])


def test_lock_is_all_exact_pins() -> None:
    """The lock exists and every non-comment line pins one exact version."""
    assert LOCK.exists(), "requirements.lock is missing"
    assert _lock_pins(), "requirements.lock carries no pins"


def test_every_runtime_dependency_is_locked() -> None:
    """Every runtime dependency in pyproject.toml appears in the lock."""
    pins = _lock_pins()
    missing = [dep for dep in _runtime_requirements() if _requirement_name(dep) not in pins]
    assert not missing, f"runtime dependencies missing from requirements.lock: {missing}"


def test_every_runtime_range_has_an_upper_bound() -> None:
    """Every runtime dependency range names an upper bound."""
    unbounded = [dep for dep in _runtime_requirements() if "<" not in dep]
    assert not unbounded, f"runtime dependencies without an upper bound: {unbounded}"
