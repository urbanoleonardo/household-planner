# Project: Household Planner (`household-planner`)

## Goal

Build and maintain a general simulator of household wealth under specified scenarios and their
comparison. A scenario is a household's starting situation plus a series of life events, and the
simulator shows the range of outcomes that could follow.

The current scenarios cover a UK household, its UK taxes, and its life events, such as childcare
and a planned house move. Other households, countries, and life events fit in by reconfiguring
life-event primitives or adding new ones. Country rules plug in via
`src/household_planner/jurisdictions/`.

## Architecture (two-stage hybrid)

Keep the two stages separate. Do not merge them into one MCMC loop.

- **Stage 1 (`calibration_pymc.py`):** Bayesian inference with `PyMC` and `ArviZ` to estimate
  posterior distributions (mu, sigma, fat-tail nu, correlations) for market and macro inputs.
  For the current scenarios these are UK CPI, the RPI-CPI wedge before and after the RPI reform,
  housing-price drift, and GBP equity returns. Export posterior draws to NetCDF or JSON.
- **Stage 2 (`engine.py`):** Vectorized `NumPy` forward Monte Carlo with a deterministic seed,
  consuming Stage 1 draws. The current scenarios use 50,000 paths over 120 months with seed
  `2026`. Keep discontinuous rules out of MCMC, such as tax cliffs, LTV gates, and annual
  estate-charge steps.

## Repository layout

- Pure domain modules live under `src/household_planner/`:
  - `config.py`
  - `inflation.py`
  - `jurisdictions/base.py` (country-agnostic `Jurisdiction` protocol)
  - `jurisdictions/uk.py` (UK tax, NI, pension, and SDLT rules)
  - `tax_and_mortgage.py` (generic mortgage amortization, LTV spreads, house-budget solver)
  - `engine.py` (vectorized forward Monte Carlo core loop)
  - `draws.py` (named random draws)
  - `macro.py` (inflation and investment returns)
  - `spending.py` (baseline household spending)
  - `ledger.py` (household balances and the monthly ledger)
  - `settlement.py` (monthly settlement of the ledger)
  - `result.py` (typed simulation result)
  - `events/` (life-event primitives, their registry, timing, timeline, and scenarios)
  - `calibration_pymc.py` (Stage 1 Bayesian calibration)
- All parameters live in YAML and load into frozen dataclasses. No magic numbers inside
  `engine.py`. `configs/*.yaml` holds synthetic examples only.
- External tracking ledgers stay outside the simulator. Python reads their snapshots one way.

## Scenario-driven design

- Keep the simulation core general.
- Put country rules behind the `Jurisdiction` interface.
- Model each kind of life event as a reusable primitive with its own config, and build scenarios
  by combining configured events. For example, two job scenarios use the same job primitive with
  different configs.
- Build only the rules the current scenarios need.

## Tooling

- Python 3.12, `uv` for environments, `ruff` for lint and format, `pytest` for tests, and marimo
  for notebooks.
- Keep the ruff settings from the original handoff, including the line length of 100.

## Python style

- Follow the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html) for
  naming and docstrings.
- Type-annotate new and changed code.
- Keep functions and modules small and focused.
- Raise clear errors and never swallow exceptions.
- Prefer readable vectorized NumPy operations.

## Plotting

- Use seaborn for statistical, categorical, and distribution plots, and matplotlib for layout and
  annotations.
- Use the `CB_SOFT` palette and a stable color for each scenario:

  ```python
  from matplotlib.colors import to_hex, to_rgb
  import seaborn as sns


  def _soften(c, f=0.35):
      r, g, b = to_rgb(c)
      return to_hex((r + (1 - r) * f, g + (1 - g) * f, b + (1 - b) * f))


  CB_SOFT = [_soften(c) for c in sns.color_palette("colorblind")]
  ```

- Give each chart one takeaway title and axis labels with units.
- Show rates as percentages with 2 decimals or proportions with 4.
- Ask before using any other visualization package, including ArviZ's plotting helpers and Plotly.
- Use the `plotting` skill from agent-kit for its named chart types.
- App charts follow the same conventions.

## Modeling

- Each new or changed assumption starts with a modeling note that gives the rule, source,
  parameters, worked examples, and expected direction and size.
- The user approves the note before the assumption is built.
- Turn the worked examples into unit tests.
- Keep modeling notes and the list of approved assumptions in `docs/modeling/`.

## Evaluation

- Once the evaluation suite exists, check modeling changes with it and report the scorecard
  result in the PR.

## Verification and baseline

- Before committing any refactor, run `uv run pytest` and compare `engine.py` against
  `tests/golden_baseline.json`, using the path count and seed recorded there.
- The golden baseline uses the synthetic example configs. Refactors match it.
- A rebaseline PR reports before and after values for all golden fields and the change in the
  gaps between the example scenarios.

## Personal data and secrets

- Never commit personal data. Load it from an external path outside the repository.
- Code, defaults, examples, tests, notebooks, and PR descriptions use generic names and synthetic
  values.
- Never commit secrets, credentials, or `.env` contents.

## App

- Every core app flow works on mobile.

## Agent guidelines

These come from agent-kit commit `46a8878`. This file takes precedence where the
two conflict.

- Follow the approved plan in small, verifiable increments. Pause and ask if the plan is unclear,
  work starts to drift, or a change is large or ambiguous.
- Stay within the requested scope. Leave out unrelated refactors, renames, and cleanup.
- Use the simplest approach that meets the goal, and mention tradeoffs that would change the
  recommendation.
- Ask before adding any dependency beyond the original set: `numpy`, `pyyaml`, `pymc`, `arviz`,
  `pytest`, `ruff`, `marimo`, and the `hatchling` build backend.
- Ask before rewriting docs outside a workstream's owned files. After a substantive change, ask
  whether docs should be updated.
- Agents may commit, push, and open PRs. Merge a PR without asking when its reviewer did not need
  to ping the user and the PR is mergeable, following the PR review rules below. If the reviewer
  needed to ping the user, the user decides whether to merge.

## Communication

- English only. Reply briefly and lead with the outcome.

## PR rules

- Each PR covers one concern, includes its tests, and leaves `main` working. Aim for about 100
  lines and split well before 1,000.
- Each branch starts with its Linear issue id, such as `hou-38-golden-baseline`. Cloud agents
  set `skip_branch_prefix_check` when opening the PR.
- PR descriptions do not include a `Resolves` line.
- A workstream edits only the files it owns. A change needed elsewhere becomes a separate issue
  for that owner.
- Shared files (`src/household_planner/config.py`, `configs/*.yaml`, `pyproject.toml`, `uv.lock`,
  `tests/golden_baseline.json`) have one open PR at a time.
- Dependent PRs are stacked on the PR they need, foundation first, and each stays independently
  reviewable. Independent PRs branch from `main`.
- Every PR passes `uv run ruff check .`, `uv run ruff format --check .`, and `uv run pytest`.

## PR review

- The author finishes local checks and any browser verification before opening the PR. As soon
  as the PR opens, the author reports the PR link, the handoff path, and the model it ran on to
  the coordinator, without waiting for CI. After pushing fixes, the author reports again right
  away.
- The coordinator picks the review lane from the changed files and starts every review at the
  same time, while CI runs.
  - **Routine:** only `app/`, `tests/app/`, or docs outside `docs/modeling/`. One reviewer does a
    combined product and code review. A UX agent reviews alongside it when the PR changes the
    user experience.
  - **High risk:** anything else, including `src/`, `configs/`, `data/`, `docs/modeling/`, the
    engine tests, `tests/golden_baseline.json`, tooling, CI, and dependency files. A product
    manager agent and the code reviewer review separately. Add the data scientist for a
    rebaseline, the tester for rebaselines, tax and pension logic, and calibration, and the UX
    agent when the PR changes the user experience.
- Prototypes without a PR get product manager and UX reviews.
- Every PR is reviewed by a fresh reviewer on a different, low-cost model family from its author.
  Check which model the author actually ran on before choosing the reviewer's model.
- The reviewer checks that the PR meets its Linear issue, follows this file and the agent-kit
  guidelines, keeps personal data out of the repository, and is consistent with
  `tests/golden_baseline.json`. The reviewer also reads any tester, product manager, and UX
  reports already available.
- On a routine PR, the combined reviewer also checks the intended product outcome and that the
  change remains generic to any user and scenario. It relies on CI for lint and the test suite
  and leaves the browser walkthrough to the UX agent. It checks the app in a browser only when
  no UX review runs.
- The author fixes all clear findings in one round. The agents that raised them recheck in
  parallel. Any other reviewer checks only the new changes when those touch its area; otherwise
  its approval stands.
- Ping the user only when the PR changes the baseline or a modeling assumption, touches tax or
  pension logic, adds a dependency, or leaves an unresolved disagreement. Do not ping when
  existing tax logic is only moved and both the golden baseline and private v3 results match
  exactly. Otherwise mark the PR ready to merge.
- Merge only after every review has passed and CI is green on the final head. When the reviewer
  did not need to ping the user and the PR is mergeable, merge it without asking. The coordinator
  merges it or tells the author to merge it. If the reviewer needed to ping the user, the user
  decides whether to merge.
- The reviewer, product manager, UX, and tester agents do not push or merge.
