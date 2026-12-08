# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Operating points the tests share, given in RevORC's units and sent in SI, inside RevORC's declared ranges."""

from __future__ import annotations

from pathlib import Path

from tango_revorc_server.mapping import celsius_to_kelvin
from tango_universal_connector.contract.surface_plant import OperatingPoint, PlantMode

CONFIG_DIR = Path(__file__).parents[1] / "configs"
"""The module configs the server ships."""
CONFIG = "revorc_module.yaml"
"""The module config the tests open sessions with."""

POWER_POINT = OperatingPoint(
    mode=PlantMode.POWER,
    brine_inlet_temperature=celsius_to_kelvin(105.0),
    brine_inlet_pressure=18.0e5,
    brine_available_mass_rate=6.0,
    brine_min_outlet_temperature=celsius_to_kelvin(70.0),
    ambient_temperature=celsius_to_kelvin(9.7),
)
"""An ORC hour: 105 °C brine at 18 bar, 6 kg/s, cooled to 70 °C at most, 9.7 °C ambient."""
HEAT_POINT = OperatingPoint(
    mode=PlantMode.HEAT,
    brine_inlet_temperature=celsius_to_kelvin(65.0),
    brine_inlet_pressure=18.0e5,
    brine_available_mass_rate=10.0,
    brine_min_outlet_temperature=celsius_to_kelvin(40.0),
    heat_demand=800.0e3,
    sink_supply_temperature=celsius_to_kelvin(90.0),
    sink_return_temperature=celsius_to_kelvin(75.0),
)
"""A heat-pump hour: 65 °C brine, 800 kW asked for, sink supplied at 90 °C and returning at 75 °C."""
OFF_POINT = OperatingPoint(mode=PlantMode.OFF, heat_demand=300.0e3)
"""An idle hour while the sink asks for 300 kW."""
