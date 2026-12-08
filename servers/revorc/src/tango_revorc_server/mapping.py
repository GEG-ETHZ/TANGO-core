# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Conversions between the surface-plant contract, in SI units, and RevORC's native rows and results.

RevORC works in °C, absolute bar, kg/s and W. Each input it takes is listed once in
``NativeQuantity`` form, with the contract field it corresponds to and both conversions, so
the rows sent to RevORC, the ranges reported to TANGO and the results read back all use the
same table. The heat pump's sink is given to RevORC as two differences (``temperature_lift_K``
from the brine inlet to the sink supply, ``sink_deltaT_K`` from supply to return), which are
the same in K as in °C.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from tango_universal_connector.contract.envelope import ModelConfigurationError
from tango_universal_connector.contract.surface_plant import (
    InputRange,
    OperatingPoint,
    PlantMode,
    PointResult,
)

CELSIUS_OFFSET_K = 273.15
"""0 °C in K."""
PASCAL_PER_BAR = 1.0e5
"""1 bar in Pa."""

RevOrcRow = dict[str, str | int | float]
"""One row of RevORC's ``predict_batch``: the keyword arguments of one operating point."""


def celsius_to_kelvin(temperature_c: float) -> float:
    """Return ``temperature_c`` (°C) in K."""
    return temperature_c + CELSIUS_OFFSET_K


def kelvin_to_celsius(temperature_k: float) -> float:
    """Return ``temperature_k`` (K) in °C."""
    return temperature_k - CELSIUS_OFFSET_K


def bar_to_pascal(pressure_bar: float) -> float:
    """Return ``pressure_bar`` (bar) in Pa."""
    return pressure_bar * PASCAL_PER_BAR


def pascal_to_bar(pressure_pa: float) -> float:
    """Return ``pressure_pa`` (Pa) in bar."""
    return pressure_pa / PASCAL_PER_BAR


def unchanged(value: float) -> float:
    """Return ``value``: the quantity has the same unit on both sides."""
    return value


@dataclass(frozen=True)
class NativeQuantity:
    """One of RevORC's inputs, the contract field it corresponds to, and the conversions between them."""

    revorc_name: str
    """RevORC's keyword, which carries its unit."""
    field: str
    """The ``OperatingPoint`` field, in SI units."""
    revorc_unit: str
    """The unit RevORC states for it in its bounds."""
    to_si: Callable[[float], float]
    """From RevORC's unit to SI."""
    from_si: Callable[[float], float]
    """From SI to RevORC's unit."""


BRINE_INLET_TEMPERATURE = NativeQuantity(
    revorc_name="T_brine_in_C",
    field="brine_inlet_temperature",
    revorc_unit="°C",
    to_si=celsius_to_kelvin,
    from_si=kelvin_to_celsius,
)
BRINE_INLET_PRESSURE = NativeQuantity(
    revorc_name="p_brine_bar",
    field="brine_inlet_pressure",
    revorc_unit="bar",
    to_si=bar_to_pascal,
    from_si=pascal_to_bar,
)
BRINE_MIN_OUTLET_TEMPERATURE = NativeQuantity(
    revorc_name="T_brine_out_min_C",
    field="brine_min_outlet_temperature",
    revorc_unit="°C",
    to_si=celsius_to_kelvin,
    from_si=kelvin_to_celsius,
)
BRINE_AVAILABLE_MASS_RATE = NativeQuantity(
    revorc_name="m_brine_max_kg_s",
    field="brine_available_mass_rate",
    revorc_unit="kg/s",
    to_si=unchanged,
    from_si=unchanged,
)
AMBIENT_TEMPERATURE = NativeQuantity(
    revorc_name="T_amb_C",
    field="ambient_temperature",
    revorc_unit="°C",
    to_si=celsius_to_kelvin,
    from_si=kelvin_to_celsius,
)
HEAT_DEMAND = NativeQuantity(
    revorc_name="heating_load_W",
    field="heat_demand",
    revorc_unit="W",
    to_si=unchanged,
    from_si=unchanged,
)
SINK_SUPPLY_TEMPERATURE = NativeQuantity(
    revorc_name="T_sink_supply_C",
    field="sink_supply_temperature",
    revorc_unit="°C",
    to_si=celsius_to_kelvin,
    from_si=kelvin_to_celsius,
)
"""Bounded by RevORC, but not one of its inputs: it derives the supply from ``temperature_lift_K``."""

BRINE_QUANTITIES = (
    BRINE_INLET_TEMPERATURE,
    BRINE_INLET_PRESSURE,
    BRINE_MIN_OUTLET_TEMPERATURE,
    BRINE_AVAILABLE_MASS_RATE,
)
"""The brine's state, which every running mode needs."""
POWER_QUANTITIES = (*BRINE_QUANTITIES, AMBIENT_TEMPERATURE)
"""RevORC's ORC inputs, besides its design."""
HEAT_QUANTITIES = (*BRINE_QUANTITIES, HEAT_DEMAND)
"""RevORC's heat-pump inputs, besides the sink's two temperature differences."""
SINK_FIELDS = (SINK_SUPPLY_TEMPERATURE.field, "sink_return_temperature")
"""The sink's temperatures, from which the heat pump's temperature differences are computed."""

REQUIRED_INPUTS: Mapping[PlantMode, tuple[str, ...]] = {
    PlantMode.POWER: tuple(quantity.field for quantity in POWER_QUANTITIES),
    PlantMode.HEAT: (*(quantity.field for quantity in HEAT_QUANTITIES), *SINK_FIELDS),
    PlantMode.OFF: (),
}
"""The ``OperatingPoint`` fields each mode needs; ``heat_demand`` is optional outside ``heat``."""
REVORC_MODES: Mapping[PlantMode, str] = {PlantMode.POWER: "ORC", PlantMode.HEAT: "HP", PlantMode.OFF: "OFF"}
"""RevORC's ``requested_mode`` for each contract mode."""

BOUNDED_QUANTITIES: Mapping[str, NativeQuantity] = {
    quantity.revorc_name: quantity for quantity in (*POWER_QUANTITIES, HEAT_DEMAND, SINK_SUPPLY_TEMPERATURE)
}
"""RevORC's bounded quantities that are contract fields, by RevORC's name."""
CHECKED_BY_REVORC = frozenset({"sink_deltaT_K"})
"""Bounded quantities that are not contract fields; RevORC checks them and reports each point outside."""
STATUS_FLAGS = (
    "within_training_bounds",
    "within_fit_limits",
    "hp_physical_status_supported",
    "hp_pressure_state_supported",
    "orc_machine_diagnostics_valid",
)
"""RevORC's status flags passed on as the result's ``flags``, by RevORC's names."""


def validity_ranges(declared_bounds: Mapping[str, Mapping[str, Any]]) -> list[InputRange]:
    """Return RevORC's declared bounds of one model as contract ranges, in SI units.

    Raises:
        RuntimeError: RevORC bounds a quantity this table does not know, or states another
            unit for it: the installed RevORC and this adapter disagree.
    """
    unknown = set(declared_bounds) - set(BOUNDED_QUANTITIES) - CHECKED_BY_REVORC
    if unknown:
        raise RuntimeError(f"RevORC declares bounds on {sorted(unknown)}, which the adapter does not map.")
    return [
        input_range(BOUNDED_QUANTITIES[name], bound)
        for name, bound in declared_bounds.items()
        if name in BOUNDED_QUANTITIES
    ]


def input_range(quantity: NativeQuantity, bound: Mapping[str, Any]) -> InputRange:
    """Return one of RevORC's bounds as a contract range, after checking the unit RevORC states."""
    if bound["unit"] != quantity.revorc_unit:
        raise RuntimeError(
            f"RevORC bounds {quantity.revorc_name} in {bound['unit']!r}; "
            f"the adapter converts it from {quantity.revorc_unit!r}.",
        )
    return InputRange(
        input=quantity.field,
        minimum=quantity.to_si(bound["min"]),
        maximum=quantity.to_si(bound["max"]),
    )


def required_values(point: OperatingPoint, position: int) -> dict[str, float]:
    """Return the fields ``point``'s mode needs, by name.

    Raises:
        ModelConfigurationError: a field the mode needs is ``None``.
    """
    values = {field: getattr(point, field) for field in REQUIRED_INPUTS[point.mode]}
    missing = [field for field, value in values.items() if value is None]
    if missing:
        raise ModelConfigurationError(
            f"Point {position} asks for {point.mode.value} but lacks {', '.join(missing)}, "
            "which RevORC needs in that mode.",
        )
    return values


def native(quantities: tuple[NativeQuantity, ...], values: Mapping[str, float]) -> RevOrcRow:
    """Return ``values`` of ``quantities`` under RevORC's names, in RevORC's units."""
    return {quantity.revorc_name: quantity.from_si(values[quantity.field]) for quantity in quantities}


def revorc_row(point: OperatingPoint, position: int, expander_stage_count: int) -> RevOrcRow:
    """Return ``point`` as one row of RevORC's ``predict_batch``, in RevORC's units."""
    values = required_values(point, position)
    demand: RevOrcRow = {} if point.heat_demand is None else {HEAT_DEMAND.revorc_name: point.heat_demand}
    mode: RevOrcRow = {"requested_mode": REVORC_MODES[point.mode], **demand}
    if point.mode is PlantMode.OFF:
        return mode
    if point.mode is PlantMode.POWER:
        return mode | native(POWER_QUANTITIES, values) | {"design_expander_stage_count": expander_stage_count}
    supply = values[SINK_SUPPLY_TEMPERATURE.field]
    return (
        mode
        | native(HEAT_QUANTITIES, values)
        | {
            "temperature_lift_K": supply - values[BRINE_INLET_TEMPERATURE.field],
            "sink_deltaT_K": supply - values["sink_return_temperature"],
        }
    )


def violation_text(violation: Mapping[str, Any]) -> str:
    """Return one of RevORC's range violations in words, in RevORC's units."""
    return (
        f"{violation['feature']} = {violation['value']:g} is {violation['direction']} "
        f"the {violation['basis']} limit {violation['limit']:g}"
    )


def point_result(point: OperatingPoint, answer: Mapping[str, Any]) -> PointResult:
    """Return RevORC's answer for ``point`` as a contract result, in SI units."""
    status, brine, prediction = answer["status"], answer["brine"], answer["prediction"]
    outlet_c = brine["outlet_temperature_C"]
    return PointResult(
        mode=point.mode,
        net_electric_power=answer["net_electric_power_W"],
        delivered_heat=answer["delivered_heat_W"],
        unmet_heat=answer["unmet_heat_W"],
        brine_outlet_temperature=None if outlet_c is None else celsius_to_kelvin(outlet_c),
        brine_used_mass_rate=brine["used_flow_kg_s"],
        operating_status=status["operating_status"],
        within_validity=status["within_declared_bounds"],
        extrapolated=status["extrapolated"],
        violations=[violation_text(violation) for violation in status["violations"]],
        warnings=[] if prediction is None else list(prediction["warnings"]),
        flags={name: status[name] for name in STATUS_FLAGS},
    )
