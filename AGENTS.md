# Household Planner conventions

This guide describes the architecture and conventions of Household Planner for contributors and
coding agents. For setup and the pull request process, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Goal

Household Planner simulates household wealth under specified scenarios and compares them. The
starting setup describes the household today: its country, each person's current job, the
current home and mortgage, named spending items, and savings pots. A scenario adds life events
that change that setup, and the simulator shows the range of outcomes that could follow.

The current examples cover a UK household and its UK taxes. Other households, countries, and life
events fit in by reconfiguring life-event primitives or adding new ones. Keep the tool generic to
any user and scenario.

## Architecture

Fitting economic models and simulating households are separate stages.

1. **Fitting.** The `*_model.py` modules fit economic drivers to historical data, using
   closed-form models where possible, and validate the results. Each fit is saved as a JSON file
   of parameter draws through `fits.py`. `calibration_pymc.py` provides optional PyMC and ArviZ
   fitting, such as the fat-tailed comparison for inflation.
2. **Simulation.** `engine.py` runs a vectorized NumPy forward Monte Carlo with a deterministic
   seed. It defaults to 50,000 paths and seed `2026`, and takes the simulation period from the
   scenario. Every run needs a complete set of saved fits, and a missing, incomplete, or
   invalid set stops it. The app uses the UK historical fits in `fits/uk` by default.
   Discontinuous rules, such as tax cliffs and loan-to-value gates, belong in this stage.

Each simulated month, the engine advances the market processes, lets life events act in the
fixed order of `Phase`, records flows in a ledger, and settles the ledger into household
balances. All random draws come from `DrawSource`, which derives an independent stream from the
seed, a source name, the household member if any, and the month, so scenarios share the same
futures.

The web app in `app/` runs locally with NiceGUI. It loads configs and runs the engine through
`app/adapter.py`.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/household_planner/` | The simulator and the economic models |
| `app/` | The local web app |
| `configs/` | Synthetic example configs and an example fit |
| `fits/uk/` | UK historical saved fits that the app uses by default |
| `data/` | Openly licensed historical series with their provenance |
| `docs/modeling/` | Modeling notes for the assumptions |
| `tests/` | Simulator tests, with app tests in `tests/app/` and evaluation checks in `tests/evaluation/` |

The [module map](docs/modules.md) has the full list of modules. In `src/household_planner/` they
fall into these groups:

- **Config and time:** frozen config dataclasses for the starting setup, YAML loading, export,
  conversion of earlier configs, and the simulation calendar.
- **Simulation core:** the monthly loop, random draws, market processes, growth, spending items
  and savings pots, the ledger, and settlement.
- **Life events:** the primitives in `events/`, with their registry, timing, timeline, and
  scenario resolution. Current jobs use the job primitive. New job, Child, New home, and
  Spending change describe later changes. A New home buys a home at a set price.
- **Country rules and mortgages:** the `Jurisdiction` protocol and country rules in
  `jurisdictions/`, and mortgage and house-budget calculations.
- **Results:** the typed result, month-by-month summaries, per-path comparisons, and stress
  cases. Total wealth is accessible savings plus pensions plus home equity.
- **Evaluation:** the checks in `evaluation/`, run with
  `uv run python -m household_planner.evaluation`.
- **Economic models:** the saved-fit format and the models that fit and validate economic
  drivers.

`app/` holds the app shell and session state, engine access and run controls, saved sets and
exports, the `inputs/` editors for Starting setup and life events, the `results/` views, and
the `models/` area.

## Design rules

- Keep the simulation core general and independent of the app.
- Put country rules behind the `Jurisdiction` interface.
- Put what is true today in the starting setup, and use life events only for changes. A current
  job and a New job share one job config.
- Model each kind of life event as a reusable primitive with its own config. Build scenarios by
  combining configured events; for example, two job scenarios use the same New job primitive
  with different configs.
- Keep household and market inputs in YAML and load them into frozen dataclasses. Keep model
  parameters out of `engine.py`.
- Request every random draw from `DrawSource` with a stable source name.
- Keep saved fits readable without the `calibration` extra.
- Build only the rules the current scenarios need.

## Modeling

- Start each new or changed assumption with a modeling note in `docs/modeling/`. Give the rule,
  sources, parameters, worked examples, expected direction and size, and limits.
- Get the note accepted by a maintainer before building the assumption.
- Turn the worked examples into unit tests.
- Model economic drivers with data-based distributions, and keep user-specific values, such as
  pay and raises, as inputs.
- Prefer simple, understandable models with clear limits, and avoid overfitting.

## Tooling and dependencies

Use Python 3.12, `uv` for environments, `ruff` for lint and formatting, `pyright` for type
checking, `pytest` for tests, and `marimo` for notebooks. `ruff` uses a line length of 100.

| Group in `pyproject.toml` | Packages |
| --- | --- |
| Core | `numpy`, `pyyaml` |
| `app` | `nicegui`, `matplotlib`, `seaborn` |
| `dev` | `pytest`, `ruff`, `pyright`, `marimo` |
| `calibration` | `pymc`, `arviz` |
| Build backend | `hatchling` |

Agree on any new dependency with a maintainer before adding it.

## Python style

- Follow the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html) for
  naming and docstrings.
- Type-annotate new and changed code.
- Keep functions and modules small and focused.
- Raise clear errors and never swallow exceptions.
- Prefer readable vectorized NumPy operations.

## App and charts

- Every core app flow works on mobile.
- Use seaborn for statistical, categorical, and distribution plots, and matplotlib for layout and
  annotations. Agree on any other visualization package with a maintainer first.
- Use the `CB_SOFT` palette in `app/style.py` and keep a stable color for each scenario.
- Give each chart one takeaway title and axis labels with units.
- Show rates as percentages with 2 decimals or as proportions with 4.

## Testing and baseline

- Add or update tests with every behavior change.
- Before opening a pull request, run `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run pyright`, and `uv run pytest` with the `dev` and `app` extras installed. App tests are
  skipped without the `app` extra, and PyMC tests are skipped without the `calibration` extra.
- `tests/golden_baseline.json` records the engine's outputs for the synthetic example configs.
  `tests/test_golden_baseline.py` checks that they match exactly with the recorded path count,
  period, seed, and NumPy version. Refactors keep it unchanged.
- A pull request that intentionally changes the baseline reports the before and after values for
  all golden fields and the change in the gaps between the example scenarios.

## Privacy and data

- Never commit personal data. Load it from a folder outside the repository.
- Use generic names and synthetic values in code, defaults, examples, tests, notebooks, issues,
  screenshots, and pull requests. `configs/` holds synthetic examples only.
- Write exported configs, saved sets, and saved fits outside the repository.
- Never commit secrets, credentials, or `.env` contents.
- Store only openly licensed data in `data/`, with its source, version, checksum, and licence in
  the folder's `metadata.yaml`. Keep datasets with restrictive terms outside the repository.
