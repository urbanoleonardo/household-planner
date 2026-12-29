#!/usr/bin/env bash
# Install the app extra and start Household Planner from this checkout.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

uv sync --locked --extra app
export PYTHONPATH="${root}/src${PYTHONPATH:+:${PYTHONPATH}}"
exec uv run --locked --extra app python -m app.main "$@"
