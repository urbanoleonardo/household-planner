"""Whole-engine evaluation against public history.

These checks replay history through the simulator. They do not change simulation outputs.
"""

from household_planner.evaluation.whole_engine import (
    CheckResult,
    Scorecard,
    evaluate,
    format_scorecard,
)

__all__ = ["CheckResult", "Scorecard", "evaluate", "format_scorecard"]
