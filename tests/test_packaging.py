"""Tests for checkout packaging and app launch imports."""

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_wheel_packages_the_src_layout() -> None:
    """Check that Hatch is told to ship household_planner from src/."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    packages = project["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]

    assert packages == ["src/household_planner"]
    assert (ROOT / "src" / "household_planner" / "__init__.py").is_file()


def test_launch_script_keeps_installed_extras() -> None:
    """Check that the launch script syncs without removing installed extras."""
    script = (ROOT / "scripts" / "run-app.sh").read_text(encoding="utf-8")

    assert "uv sync --locked --inexact --extra app" in script
    assert "uv sync --locked --extra app" not in script


def test_app_import_finds_household_planner_in_src() -> None:
    """Check that importing the app can load household_planner from src/ alone."""
    code = (
        "import sys\n"
        "sys.path = [p for p in sys.path if 'site-packages' not in p]\n"
        "import app\n"
        "import household_planner\n"
        "print(household_planner.__file__)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (
        Path(result.stdout.strip()).resolve()
        == (ROOT / "src" / "household_planner" / "__init__.py").resolve()
    )
