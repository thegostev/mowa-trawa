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

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"
LOCK = ROOT / "requirements.lock"
MAKEFILE = ROOT / "Makefile"

_EXACT_PIN = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[A-Za-z0-9][A-Za-z0-9.+!_-]*)$")
_NAME_END = re.compile(r"[<>=!~\[;\s]")


def _normalise(name: str) -> str:
    """Return the PEP 503 normalised form of a distribution name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _project() -> dict[str, object]:
    """Return the ``[project]`` table from ``pyproject.toml``."""
    with PYPROJECT.open("rb") as handle:
        project: dict[str, object] = tomllib.load(handle)["project"]
    return project


def _runtime_requirements() -> list[str]:
    """Return the runtime dependency specs from ``pyproject.toml``."""
    return list(_project()["dependencies"])  # type: ignore[arg-type]


def _dev_requirements() -> list[str]:
    """Return the dev extra dependency specs from ``pyproject.toml``."""
    extras = _project()["optional-dependencies"]
    assert isinstance(extras, dict)
    return list(extras["dev"])


def _makefile_target(name: str) -> list[str]:
    """Return the recipe lines of a Makefile target, without leading tabs."""
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    recipes: list[str] = []
    collecting = False
    for line in lines:
        if collecting and line.startswith("\t"):
            recipes.append(line[1:])
            continue
        if line.startswith(f"{name}:"):
            collecting = True
            continue
        if collecting:
            break
    assert recipes, f"Makefile has no recipe for target {name!r}"
    return recipes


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


def test_every_dev_dependency_is_locked() -> None:
    """Every dev dependency in pyproject.toml appears in the combined lock."""
    pins = _lock_pins()
    missing = [dep for dep in _dev_requirements() if _requirement_name(dep) not in pins]
    assert not missing, f"dev dependencies missing from requirements.lock: {missing}"


def test_setup_installs_from_the_lock_without_re_resolving() -> None:
    """make setup installs the lock first, then the package with --no-deps."""
    recipes = _makefile_target("setup")
    lock_install = next((i for i, r in enumerate(recipes) if "pip install -r requirements.lock" in r), None)
    assert lock_install is not None, f"setup does not install requirements.lock: {recipes}"
    editable = [r for r in recipes if "pip install -e ." in r]
    assert len(editable) == 1, f"setup does not install the package editable: {recipes}"
    assert "--no-deps" in editable[0], f"setup re-resolves dependencies: {editable[0]}"
    editable_index = recipes.index(editable[0])
    assert lock_install < editable_index, "setup installs the package before the lock"
    assert any("core.hooksPath" in r for r in recipes), f"setup does not install hooks: {recipes}"


def test_upgrade_refreshes_the_lock_reinstalls_it_and_runs_check() -> None:
    """make upgrade regenerates the lock (uv, pip-compile fallback), reinstalls it, then checks."""
    recipes = _makefile_target("upgrade")
    text = "\n".join(recipes)
    assert "uv pip compile --upgrade --extra dev pyproject.toml -o requirements.lock" in text
    assert "pip-compile --upgrade --extra dev pyproject.toml -o requirements.lock" in text
    assert "$(MAKE) setup" in recipes
    assert any(re.search(r"(\$\(MAKE\)|\bmake)\s+check\b", r) for r in recipes), (
        f"upgrade does not run check: {recipes}"
    )


def test_locked_versions_satisfy_runtime_and_dev_ranges() -> None:
    """Fail if a direct dependency is pinned outside the declared range."""
    pins = _lock_pins()
    conflicts = []
    for spec in _runtime_requirements() + _dev_requirements():
        req = Requirement(spec)
        version = pins[_normalise(req.name)]
        if version not in req.specifier:
            conflicts.append(f"{req.name}=={version} violates {req.specifier}")
    assert not conflicts, conflicts
