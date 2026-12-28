[![Project Status: WIP – Initial development is in progress, but there has not yet been a stable, usable release suitable for the public.](https://www.repostatus.org/badges/latest/wip.svg)](https://www.repostatus.org/#wip)


# Household Planner

Household Planner is a general household wealth simulator for running and comparing scenarios
built from life events. A scenario starts from a household's income, spending, assets, and debts
and adds a series of life events, such as a new job or a house move. Each kind of event is
reusable and has its own config. The simulator shows the range of outcomes that could follow.

## Install

You need [uv](https://docs.astral.sh/uv/). From the repository root, install the package and its
development tools:

```bash
uv sync --extra dev
```

## Run the checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

## Private data

`configs/` contains only synthetic examples. Keep personal data in a folder outside this
repository:

1. Create a private folder outside the repository, for example `~/household-planner-data`.
2. Copy `configs/example_household.yaml` and `configs/example_market.yaml` into that folder as
   `household.yaml` and `market.yaml`, and replace the example values with your own, keeping the
   same format.
3. Load the folder with `load_config_set`, resolve its scenarios, and run each one:

```python
from household_planner.config import EventSchema, load_config_set
from household_planner.engine import run_10y_sim
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import resolve_scenarios

schema = EventSchema(EventConfig, Timing, REGISTRY.config_types())
config = load_config_set(schema, "~/household-planner-data")

for scenario in resolve_scenarios(config.household):
    result = run_10y_sim(scenario, config.market)
    print(result.name, result.y10_p50)
```

Without a folder, `load_config_set(schema)` reads the examples in `configs/`. The folder may also
keep the `example_` file names. Never commit personal data.

To use fitted economic models in the app, put their saved fits in a `fits/` folder inside that
config folder, one JSON file per driver. The app's runs use the fits the engine supports, and
the Models area shows every saved fit there.

## Documentation

- [Module map](docs/modules.md): module boundaries, owners, inputs, and outputs.
- [AGENTS.md](AGENTS.md): architecture and contribution conventions.
