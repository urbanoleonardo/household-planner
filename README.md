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
2. Copy the YAML files from `configs/` into that folder and replace the example values with your
   own, keeping the same format.
3. Pass the paths of the files in that folder to the loader in `household_planner.config`.

The loader reads whichever path it is given, so the same code runs on the examples or on your
private data. Never commit personal data.

## Documentation

- [Module map](docs/modules.md): module boundaries, owners, inputs, and outputs.
- [AGENTS.md](AGENTS.md): architecture and contribution conventions.
