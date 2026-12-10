"""Unit tests for the one-way import rule between package layers.

The rule and the allowed matrix below mirror the table in ``AGENTS.md``. This test
walks every module under ``babciobot/`` with the ``ast`` module, resolves each
``babciobot.*`` import to its layer, and fails when a module reaches a layer its own
layer may not import. Packages that the target layout has not created yet simply do
not appear in the walk; when they appear, ``PACKAGE_LAYER`` already names their layer.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "babciobot"

# Root modules (``babciobot/config.py``, ``babciobot/golden.py``, ...) sit in `core`
# until the target layout moves them.
ROOT_MODULE_LAYER = "core"

# Layers top to bottom, as the AGENTS.md table reads. A module may import its own
# layer and every layer listed for it.
_LAYER_ROWS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("bot", "cli"), ("modes", "coach", "materials", "delivery", "llm", "images", "speech", "core")),
    (("modes",), ("coach", "materials", "delivery", "llm", "images", "speech", "core")),
    (("coach",), ("materials", "llm", "core")),
    (("materials", "delivery", "llm", "images", "speech"), ("core",)),
    (("core",), ()),
)

ALLOWED_IMPORTS: dict[str, frozenset[str]] = {
    layer: frozenset(allowed) for layers, allowed in _LAYER_ROWS for layer in layers
}

# Package name under `babciobot/` -> layer. Target-layer packages are listed before
# they exist so parallel work needs no edit here; a package missing from this map
# fails the test loudly instead of passing silently. `db/` and `session/` are part of
# `core` until they move (LAG-1168 retires `session/`).
PACKAGE_LAYER: dict[str, str] = {
    "bot": "bot",
    "cli": "cli",
    "modes": "modes",
    "coach": "coach",
    "materials": "materials",
    "delivery": "delivery",
    "llm": "llm",
    "images": "images",
    "speech": "speech",
    "core": "core",
    "db": "core",
    "session": "core",
}


def _module_parts(path: Path) -> tuple[str, ...]:
    """Return the dotted-name parts of a module file, mapping ``__init__`` to its package."""
    parts = path.relative_to(PACKAGE_ROOT).parts
    if path.name == "__init__.py":
        return ("babciobot", *parts[:-1])
    return ("babciobot", *parts[:-1], path.stem)


def _layer_of(path: Path) -> str:
    """Return the layer of a module file, failing on a package missing from the map."""
    parts = path.relative_to(PACKAGE_ROOT).parts
    if len(parts) == 1:
        return ROOT_MODULE_LAYER
    if parts[0] in PACKAGE_LAYER:
        return PACKAGE_LAYER[parts[0]]
    raise AssertionError(
        f"babciobot/{parts[0]}/ is a new package: add it to PACKAGE_LAYER in tests/unit/test_layers.py"
    )


def _layer_for_submodule(name: str) -> str:
    """Return the layer of a top-level submodule name, failing on an unmapped package."""
    if name in PACKAGE_LAYER:
        return PACKAGE_LAYER[name]
    if (PACKAGE_ROOT / f"{name}.py").is_file():
        return ROOT_MODULE_LAYER
    raise AssertionError(
        f"babciobot/{name} has no layer: add it to PACKAGE_LAYER in tests/unit/test_layers.py"
    )


def _submodule_exists(name: str) -> bool:
    """Say whether a top-level name is a module or package inside ``babciobot``."""
    return (PACKAGE_ROOT / name).is_dir() or (PACKAGE_ROOT / f"{name}.py").is_file()


def _from_candidates(node: ast.ImportFrom, package_parts: tuple[str, ...]) -> list[str]:
    """Return the dotted module paths named by one ``from ... import ...`` statement."""
    if node.level:
        base_parts = package_parts[: len(package_parts) - (node.level - 1)]
        if not base_parts:
            return []
        base = ".".join(base_parts)
        if node.module:
            return [f"{base}.{node.module}"]
        return [f"{base}.{alias.name}" for alias in node.names]
    if node.module is None:
        return []
    if node.module == "babciobot":
        return [f"babciobot.{alias.name}" for alias in node.names]
    return [node.module]


def _imported_submodules(tree: ast.AST, path: Path) -> set[str]:
    """Return the top-level babciobot submodules that one module's imports reach."""
    module_parts = _module_parts(path)
    package_parts = module_parts if path.name == "__init__.py" else module_parts[:-1]
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            candidates = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            candidates = _from_candidates(node, package_parts)
        else:
            continue
        for dotted in candidates:
            parts = dotted.split(".")
            if len(parts) >= 2 and parts[0] == "babciobot" and _submodule_exists(parts[1]):
                found.add(parts[1])
    return found


def _violations_from_source(source: str, path: Path) -> list[str]:
    """Return import-rule violations for one module's source text and file path."""
    tree = ast.parse(source, filename=str(path))
    own_layer = _layer_of(path)
    allowed = ALLOWED_IMPORTS[own_layer] | {own_layer}
    problems: list[str] = []
    for name in sorted(_imported_submodules(tree, path)):
        target_layer = _layer_for_submodule(name)
        if target_layer not in allowed:
            relative = path.relative_to(PACKAGE_ROOT)
            problems.append(
                f"{relative} imports babciobot.{name} ({own_layer} -> {target_layer}); "
                f"allowed: {sorted(allowed)}"
            )
    return problems


def _violations(path: Path) -> list[str]:
    """Return import-rule violations for one module file on disk."""
    return _violations_from_source(path.read_text(encoding="utf-8"), path)


def test_every_module_imports_only_its_allowed_layers() -> None:
    """The package follows the one-way import table in AGENTS.md."""
    problems: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        problems.extend(_violations(path))
    assert not problems, "Import rule broken:\n" + "\n".join(problems)


def test_checker_flags_an_illegal_import_and_allows_a_legal_one() -> None:
    """A synthetic upward import is reported while a downward import is not."""
    core_module = PACKAGE_ROOT / "core" / "example.py"
    bad = _violations_from_source("from babciobot.bot import app\n", core_module)
    assert bad and "core -> bot" in bad[0]
    good = _violations_from_source("from babciobot.db import schema\n", core_module)
    assert good == []


def test_new_package_must_be_added_to_the_layer_map() -> None:
    """An unmapped package fails loudly instead of passing silently."""
    with pytest.raises(AssertionError, match="PACKAGE_LAYER"):
        _layer_of(PACKAGE_ROOT / "brand_new" / "module.py")
