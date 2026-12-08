# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The conversions between the contract's SI points and RevORC's native rows, ranges and results."""

from __future__ import annotations

from typing import Any

import pytest
from points import HEAT_POINT, OFF_POINT, POWER_POINT

from tango_revorc_server.mapping import (
    celsius_to_kelvin,
    kelvin_to_celsius,
    pascal_to_bar,
    point_result,
    revorc_row,
    validity_ranges,
    violation_text,
)
from tango_universal_connector.contract.envelope import ModelConfigurationError
from tango_universal_connector.contract.surface_plant import InputRange, OperatingPoint, PlantMode

HP_BOUNDS = {
    "T_brine_in_C": {"min": 55, "max": 75, "unit": "°C"},
    "p_brine_bar": {"min": 12, "max": 24, "unit": "bar"},
    "heating_load_W": {"min": 50_000, "max": 1_000_000, "unit": "W"},
    "sink_deltaT_K": {"min": 10, "max": 25, "unit": "K"},
}
"""Part of RevORC's declared heat-pump bounds, as ``validity_bounds`` returns them."""


def test_temperatures_and_pressures_convert_both_ways() -> None:
    """°C and K, bar and Pa convert to each other."""
    assert kelvin_to_celsius(celsius_to_kelvin(65.0)) == pytest.approx(65.0, abs=1e-12)
    assert celsius_to_kelvin(0.0) == 273.15
    assert pascal_to_bar(18.0e5) == 18.0


def test_power_row_is_in_revorc_units_with_the_design() -> None:
    """A power point becomes an ORC row in °C and bar, with the configured expander design."""
    row = revorc_row(POWER_POINT, 0, expander_stage_count=2)

    assert row.pop("requested_mode") == "ORC"
    assert row.pop("design_expander_stage_count") == 2
    assert row == pytest.approx(
        {
            "T_brine_in_C": 105.0,
            "p_brine_bar": 18.0,
            "T_brine_out_min_C": 70.0,
            "m_brine_max_kg_s": 6.0,
            "T_amb_C": 9.7,
        },
        abs=1e-12,
    )


def test_heat_row_gives_the_sink_as_temperature_differences() -> None:
    """A heat point gives RevORC the lift from brine inlet to sink supply and the sink's supply-return difference."""
    row = revorc_row(HEAT_POINT, 0, expander_stage_count=1)

    assert row.pop("requested_mode") == "HP"
    assert row == pytest.approx(
        {
            "T_brine_in_C": 65.0,
            "p_brine_bar": 18.0,
            "T_brine_out_min_C": 40.0,
            "m_brine_max_kg_s": 10.0,
            "heating_load_W": 800.0e3,
            "temperature_lift_K": 25.0,
            "sink_deltaT_K": 15.0,
        },
        abs=1e-9,
    )


def test_off_row_carries_only_the_demand_if_given() -> None:
    """An idle point sends RevORC no boundary conditions, only the heat demand when TANGO gives one."""
    assert revorc_row(OFF_POINT, 0, 1) == {"requested_mode": "OFF", "heating_load_W": 300.0e3}
    assert revorc_row(OperatingPoint(mode=PlantMode.OFF), 0, 1) == {"requested_mode": "OFF"}


def test_power_row_carries_a_demand_to_track_unmet_heat() -> None:
    """A power point with a heat demand passes it on, so RevORC reports the heat left unmet."""
    point = POWER_POINT.model_copy(update={"heat_demand": 200.0e3})

    assert revorc_row(point, 0, 1)["heating_load_W"] == 200.0e3


def test_point_lacking_an_input_its_mode_needs_is_refused_by_position() -> None:
    """A point without an input its mode needs is a configuration error naming the point and the inputs."""
    point = HEAT_POINT.model_copy(update={"sink_return_temperature": None, "heat_demand": None})

    with pytest.raises(
        ModelConfigurationError,
        match="Point 3 asks for heat but lacks heat_demand, sink_return",
    ):
        revorc_row(point, 3, 1)


def test_declared_bounds_become_si_ranges_without_derived_ones() -> None:
    """RevORC's declared bounds become SI ranges; the sink's temperature difference, not a contract field, is left to RevORC."""
    ranges = validity_ranges(HP_BOUNDS)

    assert ranges == [
        InputRange(input="brine_inlet_temperature", minimum=328.15, maximum=348.15),
        InputRange(input="brine_inlet_pressure", minimum=12.0e5, maximum=24.0e5),
        InputRange(input="heat_demand", minimum=50_000, maximum=1_000_000),
    ]


def test_bound_on_an_unknown_quantity_stops_the_server() -> None:
    """A bound the adapter cannot map means the installed RevORC and the adapter disagree."""
    with pytest.raises(RuntimeError, match="T_condenser_C"):
        validity_ranges({**HP_BOUNDS, "T_condenser_C": {"min": 80, "max": 105, "unit": "°C"}})


def test_bound_in_another_unit_stops_the_server() -> None:
    """A bound in a unit other than the adapter's is refused, never converted wrongly."""
    with pytest.raises(RuntimeError, match="p_brine_bar in 'MPa'"):
        validity_ranges({"p_brine_bar": {"min": 1.2, "max": 2.4, "unit": "MPa"}})


def test_violation_is_worded_in_revorc_units() -> None:
    """A range violation reads in RevORC's names and units."""
    violation = {
        "basis": "declared",
        "feature": "T_brine_in_C",
        "value": 125.0,
        "direction": "above",
        "limit": 115,
    }

    assert violation_text(violation) == "T_brine_in_C = 125 is above the declared limit 115"


def test_answer_converts_to_si() -> None:
    """RevORC's answer comes back in K and W, with its warnings and status flags."""
    answer: dict[str, Any] = {
        "net_electric_power_W": 90_000.0,
        "delivered_heat_W": 0.0,
        "unmet_heat_W": None,
        "status": {
            "within_declared_bounds": True,
            "within_training_bounds": True,
            "within_fit_limits": None,
            "extrapolated": False,
            "violations": [],
            "operating_status": "active",
            "hp_physical_status_supported": None,
            "hp_pressure_state_supported": None,
            "orc_machine_diagnostics_valid": True,
        },
        "brine": {"outlet_temperature_C": 70.0, "used_flow_kg_s": 6.0},
        "prediction": {"warnings": ["Rejected heat reconstructed."]},
    }

    result = point_result(POWER_POINT, answer)

    assert result.brine_outlet_temperature == 343.15
    assert result.net_electric_power == 90_000.0
    assert result.within_validity is True
    assert result.warnings == ["Rejected heat reconstructed."]
    assert result.flags["orc_machine_diagnostics_valid"] is True
    assert set(result.flags) == {
        "within_training_bounds",
        "within_fit_limits",
        "hp_physical_status_supported",
        "hp_pressure_state_supported",
        "orc_machine_diagnostics_valid",
    }
