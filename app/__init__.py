"""The Household Planner app, which runs and compares scenarios on the engine."""

import sys
from pathlib import Path

# The simulator lives in src/. A checkout launch needs that directory on sys.path
# even when the project package is not installed in the active environment.
_SRC = str(Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
