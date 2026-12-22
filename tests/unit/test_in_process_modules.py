# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Finding an installed module by name, and reaching it in TANGO's process through its contract's adapter.

The tests register the stand-in modules (``stand_in_modules``) as entry points, the way a module
package's ``pyproject.toml`` would, so ``load_module`` finds them as it finds an installed package.
"""

from __future__ import annotations

from importlib.metadata import EntryPoint, EntryPoints
from pathlib import Path

import pytest
from external_model_examples import ONE_YEAR, example_settings, example_setup, example_trial_inputs
from stand_in_modules import (
    FAILING_LOOP,
    FIXED_NET_POWER_W,
    FIXED_PLANT,
    FIXED_PLANT_RANGE,
    MISCOUNTING_PLANT,
    MISSING_TEMPLATE,
)

from tango_core.core.errors import ConfigError, ConvergenceError
from tango_core.external import modules
from tango_core.external.in_process import (
    InProcessLoopBackend,
    InProcessSurfacePlantBackend,
    ModuleContractError,
)
from tango_core.external.modules import load_module
from tango_module_sdk.contract.subsurface_loop import LoopTrialDiagnostics
from tango_module_sdk.contract.surface_plant import OperatingPoint, OperatingPoints, PlantMode, PlantSetup
from tango_module_sdk.modules import MODULE_ENTRY_POINT_GROUP, SubsurfaceLoopModule, SurfacePlantModule

REGISTERED = {
    "stand_in": "stand_in_modules:STAND_IN_LOOP",
    "fixed_plant": "stand_in_modules:FIXED_PLANT",
    "broken": "stand_in_modules:NOT_A_MODULE",
}
"""The entry points the tests register: name -> what it names, as in a ``pyproject.toml``."""

PLANT_SETUP = PlantSetup(template="plant.yaml", fluid="H2O")
"""What TANGO tells the fixed plant when it opens."""


@pytest.fixture(autouse=True)
def registered_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``REGISTERED`` the installed modules."""
    installed = EntryPoints(
        EntryPoint(name=name, value=value, group=MODULE_ENTRY_POINT_GROUP)
        for name, value in REGISTERED.items()
    )

    def entry_points(*, group: str) -> EntryPoints:
        assert group == MODULE_ENTRY_POINT_GROUP
        return installed

    monkeypatch.setattr(modules, "entry_points", entry_points)


def power_points(count: int) -> OperatingPoints:
    """Return ``count`` points asking for power at 400 K."""
    return OperatingPoints(
        points=[OperatingPoint(mode=PlantMode.POWER, brine_inlet_temperature=400.0) for _ in range(count)],
    )


def test_a_module_is_found_by_its_registered_name() -> None:
    """The name a config gives finds the entry the module's package registered."""
    module = load_module("stand_in", SubsurfaceLoopModule)

    assert module.name == "stand-in loop"


def test_a_module_of_another_contract_is_refused_naming_both_contracts() -> None:
    """A plant plugged in where a loop belongs is a ConfigError before anything is built."""
    with pytest.raises(ConfigError, match="'surface-plant'.*'subsurface-loop'"):
        load_module("fixed_plant", SubsurfaceLoopModule)


def test_an_unknown_name_is_refused_listing_the_installed_modules() -> None:
    """A name no package registered is a ConfigError that lists what is installed."""
    with pytest.raises(ConfigError, match=r"'golem'.*\['broken', 'fixed_plant', 'stand_in'\]"):
        load_module("golem", SubsurfaceLoopModule)


def test_an_entry_point_that_names_no_module_entry_is_refused() -> None:
    """An entry point naming anything but a module entry is a ConfigError naming what it found."""
    with pytest.raises(ConfigError, match="str"):
        load_module("broken", SurfacePlantModule)


def test_the_loop_adapter_runs_a_module_through_the_loop_contract(tmp_path: Path) -> None:
    """Describe, start, trial, commit, and empty diagnostics for a model that reports none."""
    backend = InProcessLoopBackend.from_module(load_module("stand_in", SubsurfaceLoopModule), tmp_path)

    assert backend.describe(example_setup()) == example_settings()
    backend.start(tmp_path, None)
    result = backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    assert backend.diagnostics() == LoopTrialDiagnostics()
    backend.commit()
    assert result.production_wellhead.temperature > result.injection_wellhead.temperature


def test_a_modules_own_error_becomes_the_matching_tango_error(tmp_path: Path) -> None:
    """A module's convergence failure reaches TANGO as ConvergenceError, with its message as over REST."""
    backend = InProcessLoopBackend.from_module(FAILING_LOOP, tmp_path)
    backend.describe(example_setup())
    backend.start(tmp_path, None)

    with pytest.raises(ConvergenceError, match="^no convergence between"):
        backend.trial(0.0, ONE_YEAR, example_trial_inputs())


def test_a_model_without_its_contracts_interface_is_refused(tmp_path: Path) -> None:
    """A loop entry whose model has no trials is a ConfigError when it is built."""
    not_a_loop = SubsurfaceLoopModule(name="plant in disguise", create=FIXED_PLANT.create)  # type: ignore[arg-type]

    with pytest.raises(ConfigError, match="disguise.*RepeatableModel, the interface of its contract"):
        InProcessLoopBackend.from_module(not_a_loop, tmp_path)


def test_the_plant_adapter_offers_what_the_rest_client_offers(tmp_path: Path) -> None:
    """Describe, evaluate and bounds, as ``HttpSurfacePlantBackend`` offers them over REST."""
    backend = InProcessSurfacePlantBackend.from_module(
        load_module("fixed_plant", SurfacePlantModule),
        tmp_path,
    )

    settings = backend.describe(PLANT_SETUP)
    results = backend.evaluate(power_points(3))

    assert settings.model == "fixed plant"
    assert [point.net_electric_power for point in results.points] == pytest.approx([FIXED_NET_POWER_W] * 3)
    assert backend.bounds() == {PlantMode.POWER: [FIXED_PLANT_RANGE], PlantMode.OFF: []}


def test_a_plant_that_answers_too_few_results_breaks_its_contract(tmp_path: Path) -> None:
    """One result per point is the contract; fewer is a ModuleContractError, not a TANGO error."""
    backend = InProcessSurfacePlantBackend.from_module(MISCOUNTING_PLANT, tmp_path)
    backend.describe(PLANT_SETUP)

    with pytest.raises(ModuleContractError, match="2 results for 3 operating points"):
        backend.evaluate(power_points(3))


def test_a_failed_describe_forgets_the_earlier_settings(tmp_path: Path) -> None:
    """After a describe that fails, evaluate refuses instead of running on the earlier settings."""
    backend = InProcessSurfacePlantBackend.from_module(FIXED_PLANT, tmp_path)
    backend.describe(PLANT_SETUP)

    with pytest.raises(ConfigError, match=MISSING_TEMPLATE):
        backend.describe(PlantSetup(template=MISSING_TEMPLATE, fluid="H2O"))
    with pytest.raises(RuntimeError, match="before describe"):
        backend.evaluate(power_points(1))


def test_two_packages_registering_one_name_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name registered twice is a ConfigError naming both entries, not a silent pick of one."""
    twice = EntryPoints(
        EntryPoint(name="stand_in", value=value, group=MODULE_ENTRY_POINT_GROUP)
        for value in ("stand_in_modules:STAND_IN_LOOP", "stand_in_modules:FAILING_LOOP")
    )
    monkeypatch.setattr(modules, "entry_points", lambda *, group: twice)

    with pytest.raises(ConfigError, match="2 installed packages.*FAILING_LOOP.*STAND_IN_LOOP"):
        load_module("stand_in", SubsurfaceLoopModule)
