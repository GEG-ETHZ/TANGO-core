# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The surface-plant module check passes a plant that keeps the contract and names what another breaks."""

from __future__ import annotations

from pathlib import Path

import pytest

from tango_module_sdk.conformance import ConformanceError, PlantCase, check_surface_plant_module
from tango_module_sdk.contract.surface_plant import (
    OperatingPoint,
    OperatingPoints,
    PlantInput,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
    PointResult,
)
from tango_module_sdk.modules import SurfacePlantModule

EFFICIENCY = 0.1
"""The share of the brine's available heat the plant turns into electricity."""
SPECIFIC_HEAT_J_KG_K = 4200.0
"""The brine's specific heat (J/(kg K))."""

POWER_POINT = OperatingPoint(
    mode=PlantMode.POWER,
    brine_inlet_temperature=380.0,
    brine_available_mass_rate=5.0,
    brine_min_outlet_temperature=340.0,
)
"""An hour of electricity from 380 K brine."""
OFF_POINT = OperatingPoint(mode=PlantMode.OFF)
"""An idle hour."""
CASE = PlantCase(
    setup=PlantSetup(template="plant.yaml", fluid="H2O"),
    points=OperatingPoints(points=[POWER_POINT, OFF_POINT]),
)
"""The case every check here runs."""


class LinearPlant:
    """A plant that keeps the contract: a fixed share of the brine's heat above its lowest outlet temperature."""

    def __init__(self, template_dir: Path) -> None:
        """Read no template."""
        del template_dir

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Report a plant that makes electricity or is off."""
        del setup
        return PlantSettings(
            model="linear",
            model_version="1",
            unit="one plant",
            modes=self.modes(),
            required_inputs={
                PlantMode.POWER: [
                    PlantInput.BRINE_INLET_TEMPERATURE,
                    PlantInput.BRINE_AVAILABLE_MASS_RATE,
                    PlantInput.BRINE_MIN_OUTLET_TEMPERATURE,
                ],
                PlantMode.OFF: [],
            },
            validity={PlantMode.POWER: [], PlantMode.OFF: []},
        )

    def modes(self) -> list[PlantMode]:
        """Return the modes the plant supports."""
        return [PlantMode.POWER, PlantMode.OFF]

    def evaluate(self, inputs: OperatingPoints) -> PlantResults:
        """Return one result per point, in order."""
        return PlantResults(points=[self.result(point) for point in inputs.points])

    def result(self, point: OperatingPoint) -> PointResult:
        """Return what the plant does at ``point``."""
        if point.mode is PlantMode.OFF:
            return off_result()
        inlet_k = point.brine_inlet_temperature or 0.0
        outlet_k = point.brine_min_outlet_temperature or 0.0
        mass_rate = self.used_mass_rate(point.brine_available_mass_rate or 0.0)
        return PointResult(
            mode=point.mode,
            net_electric_power=EFFICIENCY * mass_rate * SPECIFIC_HEAT_J_KG_K * (inlet_k - outlet_k),
            delivered_heat=0.0,
            unmet_heat=None,
            brine_outlet_temperature=outlet_k,
            brine_used_mass_rate=mass_rate,
            operating_status="active",
            within_validity=True,
            extrapolated=False,
            violations=[],
            warnings=[],
            flags={},
        )

    def used_mass_rate(self, available: float) -> float:
        """Return the brine flow the plant uses (kg/s): all that is available."""
        return available


def off_result() -> PointResult:
    """Return the result of a point in which the plant is off."""
    return PointResult(
        mode=PlantMode.OFF,
        net_electric_power=0.0,
        delivered_heat=0.0,
        unmet_heat=None,
        brine_outlet_temperature=None,
        brine_used_mass_rate=0.0,
        operating_status="off",
        within_validity=None,
        extrapolated=None,
        violations=[],
        warnings=[],
        flags={},
    )


class FoulingPlant(LinearPlant):
    """A plant that remembers its evaluations: each one uses a little less brine than the one before."""

    def __init__(self, template_dir: Path) -> None:
        """Start clean."""
        super().__init__(template_dir)
        self.evaluations = 0

    def evaluate(self, inputs: OperatingPoints) -> PlantResults:
        """Count the evaluation, then evaluate."""
        self.evaluations += 1
        return super().evaluate(inputs)

    def used_mass_rate(self, available: float) -> float:
        """Use less brine with every evaluation."""
        return available / self.evaluations


class DroppingPlant(LinearPlant):
    """A plant that answers for its first point only."""

    def evaluate(self, inputs: OperatingPoints) -> PlantResults:
        """Leave out every point after the first."""
        return PlantResults(points=super().evaluate(inputs).points[:1])


class AlwaysOnPlant(LinearPlant):
    """A plant that does not name ``off`` among its modes."""

    def modes(self) -> list[PlantMode]:
        """Name ``power`` only."""
        return [PlantMode.POWER]


class LeakingPlant(LinearPlant):
    """A plant that takes brine while it is off."""

    def result(self, point: OperatingPoint) -> PointResult:
        """Take a little brine at every point."""
        return super().result(point).model_copy(update={"brine_used_mass_rate": 0.5})


def module_of(plant: type[LinearPlant]) -> SurfacePlantModule:
    """Return the entry a package of ``plant`` would register."""
    return SurfacePlantModule(name=plant.__name__, create=plant)


def test_a_plant_that_keeps_the_contract_passes(tmp_path: Path) -> None:
    """The plant names ``off``, answers each point in order and keeps nothing between calls."""
    check_surface_plant_module(module_of(LinearPlant), tmp_path, CASE)


@pytest.mark.parametrize(
    ("plant", "rule"),
    [
        (FoulingPlant, "keeps nothing"),
        (DroppingPlant, "one result per point"),
        (AlwaysOnPlant, "off"),
        (LeakingPlant, "takes no brine"),
    ],
)
def test_a_plant_that_breaks_the_contract_fails_naming_the_rule(
    plant: type[LinearPlant],
    rule: str,
    tmp_path: Path,
) -> None:
    """Each broken rule fails the check with its own message."""
    with pytest.raises(ConformanceError, match=rule):
        check_surface_plant_module(module_of(plant), tmp_path, CASE)


def test_a_case_with_a_mode_the_plant_does_not_support_fails(tmp_path: Path) -> None:
    """The case's points may ask only for modes the plant names."""
    heat = OperatingPoint(mode=PlantMode.HEAT, heat_demand=1.0e5)
    case = PlantCase(setup=CASE.setup, points=OperatingPoints(points=[heat]))

    with pytest.raises(ConformanceError, match="heat"):
        check_surface_plant_module(module_of(LinearPlant), tmp_path, case)


def test_a_case_needs_a_point() -> None:
    """An empty batch would check nothing."""
    with pytest.raises(ValueError, match="point"):
        PlantCase(setup=CASE.setup, points=OperatingPoints(points=[]))
