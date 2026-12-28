# Household Planner conventions

This guide describes the architecture and conventions of Household Planner for contributors and
coding agents. For setup and the pull request process, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Goal

Household Planner simulates household wealth under specified scenarios and compares them. A
scenario is a household's starting situation plus a series of life events, and the simulator
shows the range of outcomes that could follow.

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
   scenario. It uses the fixed market assumptions in config unless saved fits are supplied.
   Discontinuous rules, such as tax cliffs and loan-to-value gates, belong in this stage.

Each simulated month, the engine advances the market processes, lets life events act in the
fixed order of `Phase`, records flows in a ledger, and settles the ledger into household
balances. All random draws come from `DrawSource`, which derives an independent stream from the
seed, a source name, and the month, so scenarios share the same futures.

The web app in `app/` runs locally with NiceGUI. It loads configs and runs the engine through
`app/adapter.py`.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/household_planner/` | The simulator and the economic models |
| `app/` | The local web app |
| `configs/` | Synthetic example configs and an example fit |
| `data/` | Openly licensed historical series with their provenance |
| `docs/modeling/` | Modeling notes for the assumptions |
| `tests/` | Engine, model, and config tests; app tests in `tests/app/` |

The simulator modules under `src/household_planner/` are:

- **Config and time:** `config.py` (frozen config dataclasses and YAML loaders), `config_io.py`
  (YAML export), `calendar.py` (calendar months and the simulation period).
- **Simulation core:** `engine.py` (the monthly loop), `draws.py` (named random draws),
  `macro.py` (inflation and investment returns), `inflation.py` (inflation indices and estate
  charge escalation), `growth.py` (fixed and driver-linked growth), `spending.py` (baseline
  spending), `ledger.py` (balances and monthly flows), `settlement.py` (monthly settlement).
- **Life events:** `events/` holds the primitives (`country`, `job`, `child`, `housing`,
  `spending_goal`), their registry, timing, timeline, and scenario resolution.
- **Country rules and mortgages:** `jurisdictions/base.py` (the `Jurisdiction` protocol),
  `jurisdictions/uk.py` (UK tax, National Insurance, pension, and SDLT rules),
  `tax_and_mortgage.py` (mortgage amortization, loan-to-value spreads, and the house-budget
  solver).
- **Results:** `result.py` (the typed result), `monthly.py` (month-by-month summaries),
  `comparison.py` (per-path results and paired differences).
- **Economic models:** `fits.py` (the saved-fit format), `inflation_model.py`,
  `investment_model.py`, `interest_rates_model.py`, `house_prices_model.py`, and
  `calibration_pymc.py`.

The app modules under `app/` are `main.py` (entry point), `layout.py` (shell), `state.py`
(session state), `adapter.py` (engine access), `run.py` (run controls), `edits.py`, `outputs.py`,
`storage.py` and `save_dialog.py` (saved sets and exports), `style.py`, `inputs/` (editing), and
`results/` (comparison views).

## Design rules

- Keep the simulation core general and independent of the app.
- Put country rules behind the `Jurisdiction` interface.
- Model each kind of life event as a reusable primitive with its own config. Build scenarios by
  combining configured events; for example, two job scenarios use the same job primitive with
  different configs.
- Keep household and market inputs in YAML and load them into frozen dataclasses. Keep model
  parameters out of `engine.py`.
- Request every random draw from `DrawSource` with a stable source name.
- Keep saved fits readable without the `calibration` extra.
- Build only the rules the current scenarios need.
- Treat external tracking ledgers as read-only snapshots kept outside the simulator.

## Modeling

- Start each new or changed assumption with a modeling note in `docs/modeling/`. Give the rule,
  sources, parameters, worked examples, expected direction and size, and limits.
- Get the note accepted by a maintainer before building the assumption.
- Turn the worked examples into unit tests.
- Model economic drivers with data-based distributions, and keep user-specific values, such as
  pay and raises, as inputs.
- Prefer simple, understandable models with clear limits, and avoid overfitting.

## Tooling and dependencies

Use Python 3.12, `uv` for environments, `ruff` for lint and formatting, `pytest` for tests, and
`marimo` for notebooks. `ruff` uses a line length of 100.

| Group in `pyproject.toml` | Packages |
| --- | --- |
| Core | `numpy`, `pyyaml` |
| `app` | `nicegui`, `matplotlib`, `seaborn` |
| `dev` | `pytest`, `ruff`, `marimo` |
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
- Before opening a pull request, run `uv run ruff check .`, `uv run ruff format --check .`, and
  `uv run pytest` with the `dev` and `app` extras installed. App tests are skipped without the
  `app` extra, and PyMC tests are skipped without the `calibration` extra.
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
