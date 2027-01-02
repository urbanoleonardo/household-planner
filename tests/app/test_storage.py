"""Tests for saved sets and exports."""

import asyncio
import csv
import io
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.adapter import load_inputs, run_scenarios
from app.storage import (
    SETTINGS_FILE,
    STORE_VARIABLE,
    Store,
    default_store,
    household_yaml,
    market_yaml,
    results_csv,
)
from household_planner.config import ConfigError, ConfigSet
from household_planner.config_io import REPOSITORY_ROOT


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture
def store(tmp_path: Path) -> Store:
    """Return an empty store in a temporary folder."""
    return Store(tmp_path / "saved")


def _edited(config: ConfigSet) -> ConfigSet:
    """Return the inputs with one changed market assumption."""
    return replace(config, market=replace(config.market, usd_to_gbp=0.9))


def test_saved_set_round_trips_with_display_settings(store: Store, config: ConfigSet) -> None:
    """Check that inputs and display settings are saved in separate files and reloaded."""
    assert store.sets() == ()
    settings = {"house_budget_target": [300000.0, 400000.0]}
    entry = store.save("  Plan   one ", config, settings)

    assert entry.name == "Plan one"
    assert sorted(path.name for path in entry.folder.iterdir()) == [
        SETTINGS_FILE,
        "household.yaml",
        "market.yaml",
    ]
    assert "house_budget_target" not in (entry.folder / "household.yaml").read_text()
    assert store.load("plan one") == (config, settings)


def test_overwrite_and_delete(store: Store, config: ConfigSet) -> None:
    """Check that overwriting must be asked for and deleting removes a set."""
    store.save("Plan", config, {})
    with pytest.raises(ValueError, match="already exists"):
        store.save("PLAN", config, {})
    store.save("Plan", _edited(config), {}, overwrite=True)
    assert store.load("Plan")[0] == _edited(config)

    store.delete("Plan")
    assert store.sets() == ()
    with pytest.raises(ValueError, match="no saved set"):
        store.load("Plan")


def test_names_stay_inside_the_store(store: Store, config: ConfigSet) -> None:
    """Check that names cannot escape the store or share a folder."""
    first = store.save("../a/b", config, {})
    second = store.save("a b", config, {})
    assert first.folder.parent == second.folder.parent == store.folder
    assert first.folder != second.folder
    with pytest.raises(ValueError, match="Enter a name"):
        store.save("   ", config, {})


def test_store_is_outside_the_repository(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Check the default location and the refusal of a store inside the repository."""
    monkeypatch.delenv(STORE_VARIABLE, raising=False)
    assert not default_store().resolve().is_relative_to(REPOSITORY_ROOT)
    monkeypatch.setenv(STORE_VARIABLE, str(tmp_path))
    assert default_store() == tmp_path
    with pytest.raises(ConfigError, match="inside the repository"):
        Store(REPOSITORY_ROOT / "saved").sets()


def test_failed_save_keeps_the_earlier_set(
    store: Store, config: ConfigSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that inputs that cannot be reloaded leave the saved set unchanged."""
    store.save("Plan", config, {})

    def fail(_: Path) -> ConfigSet:
        raise ConfigError("synthetic problem")

    monkeypatch.setattr("app.storage.load_inputs", fail)
    with pytest.raises(ConfigError, match="synthetic problem"):
        store.save("Plan", _edited(config), {}, overwrite=True)
    monkeypatch.undo()
    assert store.load("Plan")[0] == config
    assert [path.name for path in store.folder.iterdir()] == ["set-plan"]


def _write_earlier_set(folder: Path) -> None:
    """Write an earlier-format saved set into a store folder."""
    import yaml

    from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
    from household_planner.config_io import market_priors_to_mapping
    from tests.test_config_migration import _earlier

    folder.mkdir(parents=True, exist_ok=True)
    (folder / "household.yaml").write_text(yaml.safe_dump(_earlier()), encoding="utf-8")
    market = market_priors_to_mapping(
        load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    )
    del market["usd_to_gbp"]
    (folder / "market.yaml").write_text(yaml.safe_dump(market), encoding="utf-8")
    (folder / SETTINGS_FILE).write_text(
        json.dumps({"name": "Old plan", "display_settings": {"house_budget_target": [1.0]}}),
        encoding="utf-8",
    )


def test_earlier_saved_set_opens_converted_in_memory(store: Store, config: ConfigSet) -> None:
    """Check that an earlier saved set loads converted and its files stay unchanged."""
    folder = store.folder / "set-old-plan"
    _write_earlier_set(folder)
    before = {path.name: path.read_bytes() for path in folder.iterdir()}

    loaded, settings = store.load("Old plan")

    expected = replace(
        config,
        household=replace(
            config.household,
            shared_events=tuple(
                replace(event, config=replace(event.config, amount_basis="start_month"))
                if event.type == "new_home"
                else event
                for event in config.household.shared_events
            ),
        ),
    )
    assert loaded == expected
    assert settings == {"house_budget_target": [1.0]}
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before

    store.save("Old plan", loaded, settings, overwrite=True)
    assert "country:" in (folder / "household.yaml").read_text(encoding="utf-8")
    assert store.load("Old plan")[0] == expected


def test_unconvertible_saved_set_reports_the_reason(store: Store, config: ConfigSet) -> None:
    """Check that a saved set that cannot be converted names the problem."""
    import yaml

    from tests.test_config_migration import _earlier

    folder = store.folder / "set-old-plan"
    _write_earlier_set(folder)
    raw = _earlier()
    raw["members"][1]["id"] = "part.ner"
    next(event for event in raw["shared_events"] if event["id"] == "partner_job")["config"][
        "member"
    ] = "part.ner"
    (folder / "household.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(ConfigError, match="cannot convert this saved set") as caught:
        store.load("Old plan")
    assert "part.ner" in str(caught.value)
    store.save("Current", config, {})
    assert store.load("Current")[0] == config


def test_exports(config: ConfigSet, tmp_path: Path) -> None:
    """Check that exported YAML reloads and CSV holds every output."""
    (tmp_path / "household.yaml").write_text(household_yaml(config), encoding="utf-8")
    (tmp_path / "market.yaml").write_text(market_yaml(config), encoding="utf-8")
    assert load_inputs(tmp_path) == config

    runs = tuple(run_scenarios(config, n_paths=5))
    rows = list(csv.DictReader(io.StringIO(results_csv(runs))))
    assert len(rows) == sum(len(run.outputs) for run in runs)
    first = runs[0].outputs[0]
    assert rows[0]["scenario"] == runs[0].name
    assert rows[0]["label"] == first.label
    assert float(rows[0]["value"]) == first.value
    assert {row["unit"] for row in rows} == {"GBP", "%"}


def _visit(state: Any, check: Callable[[Any, Any], Awaitable[None]]) -> None:
    """Open the shell in a simulated browser and run a check."""
    pytest.importorskip("nicegui")
    from nicegui.testing.user_simulation import user_simulation

    from app.layout import Shell

    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


@pytest.fixture
def state(config: ConfigSet, store: Store, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Return an app state whose saved sets go to the temporary store."""
    pytest.importorskip("nicegui")
    from app.state import AppState

    monkeypatch.setenv(STORE_VARIABLE, str(store.folder))
    return AppState(config, "Baseline example", n_paths=5)


def _find(user: Any, marker: str) -> Any:
    """Return the element with a marker."""
    return next(iter(user.find(marker=marker).elements))


def _name(user: Any, name: str) -> None:
    """Type a set name."""
    entry = _find(user, "set-name")
    with user:
        entry.set_value(name)


def test_dialog_saves_loads_and_deletes(state: Any, store: Store, config: ConfigSet) -> None:
    """Check saving, overwriting, loading, and deleting through the dialog."""
    edited = _edited(config)

    async def check(user: Any, shell: Any) -> None:
        state.config = edited
        state.display_settings["house_budget_target"] = [1.0, 2.0]
        user.find("Save & export").click()
        await user.should_see("No saved sets yet.")

        _name(user, "Baseline example")
        user.find(marker="save-set").click()
        await user.should_see("Baseline example is read-only.")
        assert store.sets() == ()

        _name(user, "Plan")
        user.find(marker="save-set").click()
        await user.should_see("Saved Plan.")
        assert state.set_name == "Plan" and shell.set_name.text == "Plan"
        assert not state.edited

        state.config = config
        user.find(marker="save-set").click()
        await user.should_see("Overwrite Plan?")
        user.find("Cancel").click()
        assert store.load("Plan")[0] == edited

        user.find(marker="load-baseline").click()
        await user.should_see("Your unsaved changes will be lost.")
        user.find(marker="confirm").click()
        assert state.set_name == "Baseline example" and state.config == config
        assert state.display_settings == {}

        user.find("Save & export").click()
        user.find(marker="load-0").click()
        assert state.config == edited and state.set_name == "Plan"
        assert state.display_settings == {"house_budget_target": [1.0, 2.0]}

        state.config = config
        user.find("Save & export").click()
        user.find(marker="save-set").click()
        user.find(marker="confirm").click()
        await user.should_see("Saved Plan.")
        assert store.load("Plan")[0] == config

        user.find(marker="delete-0").click()
        await user.should_see("Delete Plan?")
        user.find(marker="confirm").click()
        await user.should_see("Deleted Plan.")
        assert store.sets() == ()
        assert shell.saver.unsaved

    _visit(state, check)


def test_dialog_exports_and_reports_errors(
    state: Any, store: Store, config: ConfigSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check the export downloads, the empty results state, and a storage error."""
    from nicegui import ui

    downloads: dict[str, str] = {}
    monkeypatch.setattr(
        ui.download, "content", lambda content, name, _: downloads.update({name: content})
    )

    async def check(user: Any, shell: Any) -> None:
        user.find("Save & export").click()
        await user.should_see("Run a simulation to export results.")
        assert "disabled" in next(iter(user.find("Results (CSV)").elements)).props
        user.find("Household (YAML)").click()
        user.find("Market (YAML)").click()
        assert downloads == {
            "household.yaml": household_yaml(config),
            "market.yaml": market_yaml(config),
        }

        state.results = tuple(run_scenarios(config, n_paths=5))
        state.ran_with = config
        user.find("Close").click()
        user.find("Save & export").click()
        user.find("Results (CSV)").click()
        assert downloads["results.csv"] == results_csv(state.results)

        entry = store.save("Broken", config, {})
        (entry.folder / "market.yaml").write_text("a: [", encoding="utf-8")
        user.find("Close").click()
        user.find("Save & export").click()
        user.find(marker="load-0").click()
        await user.should_see("Could not load the set")
        assert state.config is config

    _visit(state, check)


def test_dialog_shows_why_an_earlier_set_cannot_convert(state: Any, store: Store) -> None:
    """Check that loading a saved set that cannot be converted shows the reason."""
    import yaml

    from tests.test_config_migration import _earlier

    folder = store.folder / "set-old-plan"
    _write_earlier_set(folder)
    settings = json.loads((folder / SETTINGS_FILE).read_text(encoding="utf-8"))
    settings["name"] = "Old plan"
    (folder / SETTINGS_FILE).write_text(json.dumps(settings), encoding="utf-8")
    raw = _earlier()
    raw["members"][1]["id"] = "part.ner"
    next(event for event in raw["shared_events"] if event["id"] == "partner_job")["config"][
        "member"
    ] = "part.ner"
    (folder / "household.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")

    async def check(user: Any, shell: Any) -> None:
        user.find("Save & export").click()
        user.find(marker="load-0").click()
        await user.should_see("part.ner")
        assert state.config is not None

    _visit(state, check)


def test_open_dialog_follows_the_run(
    state: Any, config: ConfigSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that an open dialog updates after a run and exports the current results."""
    from nicegui import ui

    downloads: dict[str, str] = {}
    monkeypatch.setattr(
        ui.download, "content", lambda content, name, _: downloads.update({name: content})
    )
    runs = tuple(run_scenarios(config, n_paths=5))

    async def check(user: Any, shell: Any) -> None:
        state.running, state.current = True, state.scenario_names[0]
        shell.runner.total = len(runs)
        user.find("Save & export").click()
        await user.should_see("Results can be exported once the run finishes.")
        assert "disabled" in _find(user, "load-baseline").props

        state.running, state.results, state.ran_with = False, runs, config
        with user:
            shell.refresh_results()
        assert "disabled" not in _find(user, "load-baseline").props
        assert "disabled" not in next(iter(user.find("Results (CSV)").elements)).props

        state.results = runs[1:]
        user.find("Results (CSV)").click()
        assert downloads["results.csv"] == results_csv(runs[1:])

    _visit(state, check)
