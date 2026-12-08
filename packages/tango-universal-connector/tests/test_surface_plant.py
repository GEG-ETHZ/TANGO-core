# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The surface-plant contract over real HTTP, with a stand-in plant module behind the SDK's server.

The stand-in is a simple, deterministic plant: it shows that a stateless module of a second
module type is served by the same kit and reached by the same client plumbing as RAFT, and
that what TANGO reads back equals what the module computes in its own process.
"""

from __future__ import annotations

from collections.abc import Generator
from http import HTTPStatus

import pytest
from live_server import serving

from tango_core.core.errors import ConfigError
from tango_module_sdk.contract.envelope import ModelConfigurationError
from tango_module_sdk.contract.routes import TRIAL
from tango_module_sdk.contract.surface_plant import (
    SURFACE_PLANT,
    InputRange,
    OperatingPoint,
    OperatingPoints,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
    PointResult,
)
from tango_module_sdk.server import create_app
from tango_universal_connector.errors import ExternalProtocolError
from tango_universal_connector.plant_client import HttpSurfacePlantBackend, connect_surface_plant

STAND_IN_CONFIG = "stand_in_plant.yaml"
"""The only config file the stand-in module knows."""
POWER_INPUTS = [
    "brine_inlet_temperature",
    "brine_inlet_pressure",
    "brine_available_mass_rate",
    "ambient_temperature",
]
CP_BRINE = 4200.0
"""The stand-in's brine heat capacity (J/(kg K))."""
EFFICIENCY = 0.1
"""The stand-in's share of the heat it turns into electricity."""
OUTLET_COOLING_K = 30.0
"""How much the stand-in cools the brine (K)."""


class StandInPlant:
    """A plant module that turns 10 % of the heat it takes from the brine into electricity."""

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Read the stand-in's config file and report what it supports."""
        if setup.config != STAND_IN_CONFIG:
            raise ModelConfigurationError(
                f"There is no config file {setup.config!r} in the stand-in's config folder.",
            )
        return PlantSettings(
            model="stand-in plant",
            model_version="1",
            unit="one stand-in unit",
            modes=[PlantMode.POWER, PlantMode.OFF],
            required_inputs={PlantMode.POWER: POWER_INPUTS, PlantMode.OFF: []},
            validity={
                PlantMode.POWER: [InputRange(input="brine_inlet_temperature", minimum=360.0, maximum=400.0)],
            },
        )

    def evaluate(self, points: OperatingPoints) -> PlantResults:
        """Return one result per point."""
        return PlantResults(points=[self.point(p) for p in points.points])

    @staticmethod
    def point(point: OperatingPoint) -> PointResult:
        """Evaluate one point."""
        if point.mode is PlantMode.OFF:
            return PointResult(
                mode=point.mode,
                net_electric_power=0.0,
                delivered_heat=0.0,
                unmet_heat=point.heat_demand,
                brine_outlet_temperature=None,
                brine_used_mass_rate=0.0,
                operating_status="off",
                within_validity=None,
                extrapolated=None,
                violations=[],
                warnings=[],
                flags={},
            )
        missing = [name for name in POWER_INPUTS if getattr(point, name) is None]
        if missing:
            raise ModelConfigurationError(f"A power point needs {', '.join(missing)}.")
        assert point.brine_inlet_temperature is not None and point.brine_available_mass_rate is not None
        heat = point.brine_available_mass_rate * CP_BRINE * OUTLET_COOLING_K
        within = 360.0 <= point.brine_inlet_temperature <= 400.0
        return PointResult(
            mode=point.mode,
            net_electric_power=EFFICIENCY * heat,
            delivered_heat=0.0,
            unmet_heat=None,
            brine_outlet_temperature=point.brine_inlet_temperature - OUTLET_COOLING_K,
            brine_used_mass_rate=point.brine_available_mass_rate,
            operating_status="active",
            within_validity=within,
            extrapolated=not within,
            violations=[] if within else ["brine_inlet_temperature outside 360 to 400 K"],
            warnings=[],
            flags={"stand_in": True},
        )


def power_point(temperature: float, mass_rate: float = 6.0) -> OperatingPoint:
    """Return a power point at ``temperature`` (K)."""
    return OperatingPoint(
        mode=PlantMode.POWER,
        brine_inlet_temperature=temperature,
        brine_inlet_pressure=18e5,
        brine_available_mass_rate=mass_rate,
        ambient_temperature=283.15,
    )


@pytest.fixture
def plant() -> Generator[HttpSurfacePlantBackend, None, None]:
    """A backend to the stand-in plant module on a live local server, with its session open."""
    app = create_app(StandInPlant, model_name="stand-in plant", contract=SURFACE_PLANT)
    with serving(app) as url:
        backend = connect_surface_plant(url)
        backend.describe(PlantSetup(config=STAND_IN_CONFIG, fluid="H2O"))
        try:
            yield backend
        finally:
            backend.close()


def test_over_http_the_results_equal_the_modules_own() -> None:
    """A batch evaluated over HTTP gives exactly what the module computes in its own process."""
    points = OperatingPoints(
        points=[power_point(370.0 + k * 0.37) for k in range(24)]
        + [OperatingPoint(mode=PlantMode.OFF, heat_demand=5e5)],
    )
    app = create_app(StandInPlant, model_name="stand-in plant", contract=SURFACE_PLANT)
    with serving(app) as url:
        backend = connect_surface_plant(url)
        backend.describe(PlantSetup(config=STAND_IN_CONFIG, fluid="H2O"))

        over_http = backend.evaluate(points)

    assert over_http == StandInPlant().evaluate(points)


def test_the_session_reports_the_modules_settings_and_bounds(plant: HttpSurfacePlantBackend) -> None:
    """``bounds`` gives the validity the module reported when the session opened."""
    assert plant.bounds() == {
        PlantMode.POWER: [InputRange(input="brine_inlet_temperature", minimum=360.0, maximum=400.0)],
    }


def test_an_evaluation_sent_twice_gets_the_same_answer(plant: HttpSurfacePlantBackend) -> None:
    """A stateless module keeps nothing between calls."""
    points = OperatingPoints(points=[power_point(375.0), power_point(405.0)])

    assert plant.evaluate(points) == plant.evaluate(points)


def test_a_point_outside_the_modules_range_is_reported_not_refused(plant: HttpSurfacePlantBackend) -> None:
    """The module reports a point outside its ranges; judging it is TANGO's (PR #158, D7)."""
    (result,) = plant.evaluate(OperatingPoints(points=[power_point(405.0)])).points

    assert result.within_validity is False
    assert result.violations == ["brine_inlet_temperature outside 360 to 400 K"]


def test_a_config_file_the_module_cannot_read_is_a_config_error() -> None:
    """The module's configuration error reaches TANGO as its own ``ConfigError``."""
    app = create_app(StandInPlant, model_name="stand-in plant", contract=SURFACE_PLANT)
    with serving(app) as url:
        backend = connect_surface_plant(url)

        with pytest.raises(ConfigError, match="no config file 'missing.yaml'"):
            backend.describe(PlantSetup(config="missing.yaml", fluid="H2O"))


def test_a_point_missing_an_input_its_mode_needs_is_a_config_error(plant: HttpSurfacePlantBackend) -> None:
    """A power point without the inputs the module requires is refused as TANGO's configuration's fault."""
    with pytest.raises(ConfigError, match="ambient_temperature"):
        plant.evaluate(
            OperatingPoints(
                points=[
                    OperatingPoint(
                        mode=PlantMode.POWER,
                        brine_inlet_temperature=380.0,
                        brine_inlet_pressure=18e5,
                        brine_available_mass_rate=6.0,
                    ),
                ],
            ),
        )


def test_a_stateless_server_answers_no_trials(plant: HttpSurfacePlantBackend) -> None:
    """A stateless module's server has evaluations, not trials or commits."""
    session = plant.session_id
    answer = plant._client.post(
        TRIAL.path_for(session),
        json={"trial_id": 1, "t_start": 0, "t_end": 1, "inputs": {"points": []}},
    )

    assert answer.status_code in (HTTPStatus.NOT_FOUND, HTTPStatus.METHOD_NOT_ALLOWED)


def test_a_server_of_another_module_type_is_refused() -> None:
    """A surface-plant client refuses a server of the subsurface-loop contract before opening a session."""
    from tango_universal_connector.wire import SUBSURFACE_LOOP  # noqa: PLC0415 -- TANGO's side, only here

    loop_app = create_app(StandInPlant, model_name="not a plant", contract=SUBSURFACE_LOOP)
    with serving(loop_app) as url:
        backend = connect_surface_plant(url)

        with pytest.raises(ConfigError, match="'subsurface-loop' contract"):
            backend.describe(PlantSetup(config=STAND_IN_CONFIG, fluid="H2O"))


def test_an_answer_with_the_wrong_number_of_results_breaks_the_protocol() -> None:
    """The client refuses an answer that does not hold one result per point."""

    class OneShortPlant(StandInPlant):
        def evaluate(self, points: OperatingPoints) -> PlantResults:
            return PlantResults(points=[self.point(p) for p in points.points[1:]])

    app = create_app(OneShortPlant, model_name="one short", contract=SURFACE_PLANT)
    with serving(app) as url:
        backend = connect_surface_plant(url)
        backend.describe(PlantSetup(config=STAND_IN_CONFIG, fluid="H2O"))

        with pytest.raises(ExternalProtocolError, match="1 results for 2 operating points"):
            backend.evaluate(OperatingPoints(points=[power_point(375.0), power_point(380.0)]))


def test_a_sink_returning_warmer_than_supplied_is_refused_by_the_contract() -> None:
    """The contract itself refuses an impossible heat sink, before anything is sent."""
    with pytest.raises(ValueError, match="sink_return_temperature"):
        OperatingPoint(mode=PlantMode.HEAT, sink_supply_temperature=350.0, sink_return_temperature=360.0)
