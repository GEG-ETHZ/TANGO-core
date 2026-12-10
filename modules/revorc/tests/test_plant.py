# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RevORC itself behind the surface-plant contract: settings, results and refusals."""

from __future__ import annotations

from pathlib import Path

import pytest
import revorchp_sm
from points import HEAT_POINT, OFF_POINT, POWER_POINT, TEMPLATE, TEMPLATE_DIR
from revorchp_sm.api import predict_batch

from tango_module_sdk.contract.envelope import ModelConfigurationError, ModelPhysicsError
from tango_module_sdk.contract.surface_plant import (
    InputRange,
    OperatingPoints,
    PlantMode,
    PlantSettings,
    PlantSetup,
)
from tango_revorc_module.mapping import celsius_to_kelvin, revorc_row
from tango_revorc_module.plant import RevOrcPlant

BATCH = OperatingPoints(points=[POWER_POINT, HEAT_POINT, OFF_POINT])


@pytest.fixture
def plant() -> RevOrcPlant:
    """A RevORC module described with the shipped template."""
    module = RevOrcPlant(TEMPLATE_DIR)
    module.describe(PlantSetup(template=TEMPLATE, fluid="H2O"))
    return module


def ranges(settings: PlantSettings, mode: PlantMode) -> dict[str, InputRange]:
    """Return the validity ranges ``settings`` reports for ``mode``, by input."""
    return {item.input: item for item in settings.validity[mode]}


def test_settings_name_the_model_its_modes_and_inputs() -> None:
    """A session reports RevORC, its installed version, its three modes and the inputs each needs."""
    settings = RevOrcPlant(TEMPLATE_DIR).describe(PlantSetup(template=TEMPLATE, fluid="H2O"))

    assert (settings.model, settings.model_version) == ("RevORCHP-SM", revorchp_sm.__version__)
    assert settings.modes == [PlantMode.POWER, PlantMode.HEAT, PlantMode.OFF]
    assert "one-stage expander" in settings.unit
    assert settings.required_inputs[PlantMode.OFF] == []
    assert "ambient_temperature" in settings.required_inputs[PlantMode.POWER]
    assert {"heat_demand", "sink_supply_temperature", "sink_return_temperature"} <= set(
        settings.required_inputs[PlantMode.HEAT],
    )


def test_settings_give_revorc_declared_ranges_in_si() -> None:
    """A session reports RevORC's declared ranges in K and Pa."""
    settings = RevOrcPlant(TEMPLATE_DIR).describe(PlantSetup(template=TEMPLATE, fluid="water"))
    power, heat = ranges(settings, PlantMode.POWER), ranges(settings, PlantMode.HEAT)

    brine_inlet = power["brine_inlet_temperature"]
    assert [brine_inlet.minimum, brine_inlet.maximum] == pytest.approx([368.15, 388.15])
    assert (power["brine_inlet_pressure"].minimum, power["brine_inlet_pressure"].maximum) == (12.0e5, 24.0e5)
    assert heat["sink_supply_temperature"].maximum == pytest.approx(373.15)
    assert "sink_return_temperature" not in heat
    assert settings.validity[PlantMode.OFF] == []


def test_two_stage_design_reports_the_two_stage_ranges(tmp_path: Path) -> None:
    """The two-stage design reports the two-stage ORC's wider ambient range."""
    (tmp_path / "two_stage.yaml").write_text(
        "backend: joblib\ndesign_expander_stage_count: 2\n",
        encoding="utf-8",
    )

    settings = RevOrcPlant(tmp_path).describe(PlantSetup(template="two_stage.yaml", fluid="H2O"))

    assert "two-stage expander" in settings.unit
    assert ranges(settings, PlantMode.POWER)["ambient_temperature"].minimum == pytest.approx(
        celsius_to_kelvin(-15.2),
    )


def test_brine_other_than_water_is_refused() -> None:
    """RevORC is fitted for water, so a session with another brine is refused."""
    with pytest.raises(ModelConfigurationError, match="TANGO's brine is 'CO2'"):
        RevOrcPlant(TEMPLATE_DIR).describe(PlantSetup(template=TEMPLATE, fluid="CO2"))


def test_results_are_revorc_answers_in_si(plant: RevOrcPlant) -> None:
    """Each result is RevORC's answer for the same row: power exported by the ORC, consumed by the heat pump."""
    answers = predict_batch([revorc_row(point, i, 1) for i, point in enumerate(BATCH.points)])

    results = plant.evaluate(BATCH).points

    for result, answer in zip(results, answers, strict=True):
        assert result.net_electric_power == answer["net_electric_power_W"]
        assert result.delivered_heat == answer["delivered_heat_W"]
        assert result.unmet_heat == answer["unmet_heat_W"]
        assert result.brine_used_mass_rate == answer["brine"]["used_flow_kg_s"]
        assert result.operating_status == answer["status"]["operating_status"]
    assert results[0].brine_outlet_temperature == celsius_to_kelvin(
        answers[0]["brine"]["outlet_temperature_C"],
    )
    assert results[0].net_electric_power > 0
    assert results[1].net_electric_power < 0
    assert results[1].delivered_heat > 0


def test_idle_point_uses_no_brine_and_leaves_the_demand_unmet(plant: RevOrcPlant) -> None:
    """An idle point takes no brine, delivers nothing and leaves the whole demand unmet."""
    result = plant.evaluate(OperatingPoints(points=[OFF_POINT])).points[0]

    assert (result.net_electric_power, result.delivered_heat, result.unmet_heat) == (0.0, 0.0, 300.0e3)
    assert (result.brine_outlet_temperature, result.brine_used_mass_rate) == (None, 0.0)
    assert (result.operating_status, result.within_validity) == ("off", None)


def test_same_points_give_the_same_results(plant: RevOrcPlant) -> None:
    """RevORC keeps nothing between calls: the same batch gives the same results."""
    assert plant.evaluate(BATCH) == plant.evaluate(BATCH)


def test_point_outside_the_declared_range_is_reported(plant: RevOrcPlant) -> None:
    """A point outside RevORC's declared range is evaluated and reported as extrapolated, with the violation."""
    point = POWER_POINT.model_copy(update={"brine_inlet_temperature": celsius_to_kelvin(125.0)})

    result = plant.evaluate(OperatingPoints(points=[point])).points[0]

    assert (result.within_validity, result.extrapolated) == (False, True)
    assert any(
        text.startswith("T_brine_in_C = 125 is above the declared limit 115") for text in result.violations
    )


def test_point_lacking_an_input_is_refused(plant: RevOrcPlant) -> None:
    """A point without an input its mode needs is refused before RevORC is called."""
    point = POWER_POINT.model_copy(update={"ambient_temperature": None})

    with pytest.raises(ModelConfigurationError, match="Point 1 asks for power but lacks ambient_temperature"):
        plant.evaluate(OperatingPoints(points=[POWER_POINT, point]))


def test_point_revorc_cannot_run_is_a_physics_error(plant: RevOrcPlant) -> None:
    """A point RevORC refuses is a physics error naming the row."""
    point = POWER_POINT.model_copy(update={"brine_min_outlet_temperature": celsius_to_kelvin(110.0)})

    with pytest.raises(ModelPhysicsError, match="row 1"):
        plant.evaluate(OperatingPoints(points=[POWER_POINT, point]))


def test_evaluate_before_describe_is_a_programming_error() -> None:
    """Evaluating before a session is described is a programming error, not a model error."""
    with pytest.raises(RuntimeError, match="before describe"):
        RevOrcPlant(TEMPLATE_DIR).evaluate(BATCH)
