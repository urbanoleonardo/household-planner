# Contributing

Thanks for helping with Household Planner. [AGENTS.md](AGENTS.md) describes the architecture,
coding style, and privacy rules that every change follows.

## Before you start

- Report bugs and suggest features in a GitHub issue. Describe what you expected and what
  happened, using synthetic example data.
- Open an issue before a large change, a new dependency, or a change to a modeling assumption,
  so a maintainer can agree on the approach.
- Report security problems privately, as described in [SECURITY.md](SECURITY.md).

## Set up

Install [uv](https://docs.astral.sh/uv/), then from the repository root run:

```bash
uv sync --locked --extra dev --extra app
```

Add `--extra calibration` if you work on the PyMC fitting code.

To try the app with the synthetic example household and the committed UK historical fits:

```bash
./scripts/run-app.sh
```

To use your own household or a refreshed fit set, keep that folder outside the repository. See
[Fit economic models](README.md#fit-economic-models) for details.

```bash
uv run python -m household_planner.fit_all ~/household-planner-data
./scripts/run-app.sh ~/household-planner-data
```

## Run the checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
```

Use `uv run ruff format .` to apply formatting. `pyright` checks the types in
`src/household_planner/` and `app/`. CI runs the same checks on every pull request,
including the slow tests, and splits the test files over several processes with
`uv run python -m tests.run_parallel`.

Tests that take a few seconds are marked `slow`. For a quicker run, skip them with
`uv run pytest -m "not slow"`.

A separate `calibration` CI job also installs the `calibration` extra and runs the PyMC tests
that the default checks skip.

## Make a change

- Keep each pull request to one concern, include its tests, and leave `main` working.
- Size a pull request by that concern and a reviewable diff. A coherent change may be a few
  hundred lines when splitting it would only add handoffs. Split a change well before 1,000
  lines.
- Keep pull requests separate unless combining them makes the change easier to review. Stack
  dependent pull requests so each one stays independently reviewable.
- Update the documentation that your change affects.
- For a new or changed modeling assumption, write a modeling note in `docs/modeling/` first.
- Check app changes on both desktop and mobile widths.

## Open a pull request

Branch from `main` and fill in the pull request template:

- **What** the change does.
- **Why** it is needed.
- **How to review** it, including the impact on the golden baseline, the checks you ran, any new
  dependencies, and confirmation that it contains no personal data.

Point out any change to a modeling assumption or to tax or pension logic.

## Privacy

Never include personal financial data in issues, commits, screenshots, or pull requests. Use the
synthetic examples in `configs/` or other invented values.
