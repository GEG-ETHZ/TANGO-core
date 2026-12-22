# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Stand-in modules of both contracts, registered by the tests as a module package would register them.

``STAND_IN_LOOP`` builds the stand-in loop (``stand_in_loop.StandInBackend``) and reports no
diagnostics; ``PROFILED_LOOP`` builds the stand-in loop that reports its well profile and a
statistic (``profiled_loop.ProfiledLoop``); ``FIXED_PLANT`` builds a plant that answers every point
with the same result. ``FAILING_LOOP`` and ``MISCOUNTING_PLANT`` each break their contract in one
way. ``STAND_IN_ENTRY_POINTS`` registers them under the names the tests use.
"""

from __future__ import annotations

from pathlib import Path

from external_model_examples import example_settings, initial_rock_temperature
from profiled_loop import PROFILED_LOOP_NAME, ProfiledLoop
from stand_in_loop import StandInBackend

from tango_module_sdk.contract.envelope import ModelConfigurationError, ModelConvergenceError
from tango_module_sdk.contract.subsurface_loop import (
    LoopSettings,
    LoopSetup,
    LoopTrialInputs,
    LoopTrialResult,
)
from tango_module_sdk.contract.surface_plant import (
    InputRange,
    OperatingPoints,
    PlantInput,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
    PointResult,
)
from tango_module_sdk.modules import SubsurfaceLoopModule, SurfacePlantModule

FIXED_NET_POWER_W = 1.0e6
"""The net electric power (W) the fixed plant answers every point with."""
FIXED_PLANT_RANGE = InputRange(input=PlantInput.BRINE_INLET_TEMPERATURE, minimum=350.0, maximum=450.0)
"""The one range the fixed plant declares for ``power``."""
MISSING_TEMPLATE = "missing.yaml"
"""A template the fixed plant cannot find."""


def stand_in_loop(template_dir: Path) -> StandInBackend:
    """Build the stand-in loop for the example site; it reads nothing from ``template_dir``."""
    del template_dir
    return StandInBackend(example_settings(), initial_rock_temperature())


class FixedPlant:
    """A plant that answers every operating point with the same result."""

    def __init__(self, template_dir: Path) -> None:
        """Read nothing from ``template_dir``."""
        del template_dir

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Report a plant that makes electricity within ``FIXED_PLANT_RANGE``; refuse ``MISSING_TEMPLATE``."""
        if setup.template == MISSING_TEMPLATE:
            raise ModelConfigurationError(f"Template {setup.template} not found.")
        return PlantSettings(
            model="fixed plant",
            model_version="1",
            unit="one fixed unit",
            modes=[PlantMode.POWER, PlantMode.OFF],
            required_inputs={PlantMode.POWER: [PlantInput.BRINE_INLET_TEMPERATURE], PlantMode.OFF: []},
            validity={PlantMode.POWER: [FIXED_PLANT_RANGE], PlantMode.OFF: []},
        )

    def evaluate(self, inputs: OperatingPoints) -> PlantResults:
        """Answer each point with ``FIXED_NET_POWER_W``."""
        return PlantResults(points=[fixed_result(point.mode) for point in inputs.points])


def fixed_result(mode: PlantMode) -> PointResult:
    """Return the fixed plant's result for a point in ``mode``."""
    return PointResult(
        mode=mode,
        net_electric_power=FIXED_NET_POWER_W,
        delivered_heat=0.0,
        unmet_heat=None,
        brine_outlet_temperature=330.0,
        brine_used_mass_rate=10.0,
        operating_status="active",
        within_validity=True,
        extrapolated=False,
        violations=[],
        warnings=[],
        flags={},
    )


class MiscountingPlant(FixedPlant):
    """A plant that answers one result too few."""

    def evaluate(self, inputs: OperatingPoints) -> PlantResults:
        """Drop the last point's result."""
        return PlantResults(points=super().evaluate(inputs).points[:-1])


class FailingLoop:
    """A loop whose solver never converges, as a module outside TANGO reports it."""

    def __init__(self, template_dir: Path) -> None:
        """Read nothing from ``template_dir``."""
        del template_dir

    def describe(self, setup: LoopSetup) -> LoopSettings:
        """Report the example site."""
        del setup
        return example_settings()

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Start nothing."""
        del run_dir, output_dir

    def trial(self, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Fail, with the SDK's error for a solver that did not converge."""
        del inputs
        raise ModelConvergenceError(f"no convergence between t = {t_start} s and {t_end} s")

    def commit(self) -> None:
        """Commit nothing."""


STAND_IN_LOOP = SubsurfaceLoopModule(name="stand-in loop", create=stand_in_loop)
"""The stand-in loop's entry."""
PROFILED_LOOP = SubsurfaceLoopModule(name="profiled loop", create=ProfiledLoop)
"""The profiled loop's entry."""
FIXED_PLANT = SurfacePlantModule(name="fixed plant", create=FixedPlant)
"""The fixed plant's entry."""
FAILING_LOOP = SubsurfaceLoopModule(name="failing loop", create=FailingLoop)
"""The failing loop's entry."""
MISCOUNTING_PLANT = SurfacePlantModule(name="miscounting plant", create=MiscountingPlant)
"""The miscounting plant's entry."""
NOT_A_MODULE = "a string, not a module entry"
"""What a broken entry point might name instead of a module entry."""

STAND_IN_ENTRY_POINTS = {
    "stand_in": "stand_in_modules:STAND_IN_LOOP",
    PROFILED_LOOP_NAME: "stand_in_modules:PROFILED_LOOP",
    "failing_loop": "stand_in_modules:FAILING_LOOP",
    "fixed_plant": "stand_in_modules:FIXED_PLANT",
}
"""The stand-in modules the tests install: name -> what it names, as in a module's ``pyproject.toml``."""
