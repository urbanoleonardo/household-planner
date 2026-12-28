"""Tests that the module map matches the simulator's modules."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = re.compile(r"`(src/household_planner/[\w/]+\.py)`")


def _listed() -> set[str]:
    """Return the simulator module paths that the module map names."""
    text = (ROOT / "docs" / "modules.md").read_text(encoding="utf-8")
    return set(MODULE_PATH.findall(text))


def _modules() -> set[str]:
    """Return the paths of every module in the simulator package."""
    package = ROOT / "src" / "household_planner"
    return {path.relative_to(ROOT).as_posix() for path in package.rglob("*.py")}


def test_module_map_lists_every_module() -> None:
    """Check that docs/modules.md names every module in src/household_planner/."""
    missing = sorted(_modules() - _listed())

    assert not missing, f"Add these modules to docs/modules.md: {', '.join(missing)}"


def test_module_map_lists_only_existing_modules() -> None:
    """Check that every simulator module named in docs/modules.md exists."""
    unknown = sorted(_listed() - _modules())

    assert not unknown, f"Remove these modules from docs/modules.md: {', '.join(unknown)}"
