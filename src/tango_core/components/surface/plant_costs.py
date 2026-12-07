# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

r"""Cost formulas for a surface plant's equipment and its gathering pipe.

Each function prices one piece of equipment from its run-mean power or heat
duty; ``GraphSurface.cost_items`` applies them to its nodes.

Sources: every formula here except ``heat_exchanger_duty_cost`` is genGEO's
surface-plant and gathering-pipe cost model, read from its code (Adams &
Schädle 2020; see docs/SOURCES.md#adams2020gengeo), with the water fluid
factors whatever the fluid. genGEO's code cites no primary source for its
coefficients or for the cost-index base year; the pump term matches GETEM's
(DOE 2016; see docs/SOURCES.md#doe2016getem). Neither the primary sources
nor the base year have been checked (``.agent/FINDINGS.md`` F29).

Sign convention: ``GraphSurface``'s TESPy wiring gives pumps positive node
power and turbines negative. Every formula takes the magnitude of the node
value before raising it to a fractional power, so it holds whatever a plant's
port wiring, where a negative base would give NaN.

Known scope limits:

- **Heat exchangers cost nothing by default.** Each ``HeatExchanger`` and
  ``SimpleHeatExchanger`` that is not a cooler or condenser is priced by
  ``heat_exchanger_area_cost`` or ``heat_exchanger_duty_cost``, whose
  coefficients default to 0 in the economic config. Until they are set, a
  pure direct-heat plant has a plant capital cost of 0, and its LCOH
  understates the true cost. Coolers and condensers are priced by
  ``cooling_tower_cost`` instead, never as heat exchangers too: the tower
  cost already covers the equipment that rejects their heat, so pricing
  them both ways would count it twice.
- **No cost-year interpolation.** One fixed-year cost-index snapshot
  (``core/economic_constants.py``) is used, since tango has no calendar.
"""

from __future__ import annotations

from enum import StrEnum

from tango_core.core.economic_constants import (
    BEC_MARKUP,
    PPI_HX,
    PPI_PE,
    PPI_PIPE,
    PPI_PUMP,
    PPI_T_G,
    TEC_MULTIPLIER,
    X_IC_SURFACE,
    X_PC_SURFACE,
)


class HxCostBasis(StrEnum):
    """What a heat exchanger's capital cost is sized on, set per node by ``cost_basis``."""

    DUTY = "duty"
    """Its run-mean heat duty ``|Q|``. The default."""
    AREA = "area"
    """Its area, ``kA / U``: TESPy's run-mean ``kA`` over the node's ``overall_heat_transfer_coefficient_W_per_m2K``.
    Only a two-sided ``HeatExchanger`` has a ``kA``."""


DEFAULT_TEMPERATURE_RANGE_K: float = 0.0
"""Condensation temperature range (K) passed to the BAC regression; no template sets one."""

_BAC_COEFFS_WET: dict[str, tuple[float, float, float, float]] = {
    "cooling": (5.58e3, 0.0, -1.77e1, 1.96e2),
    "condensing": (4.08e3, -1.54e-2, -1.24e1, 0.0),
}
_BAC_COEFFS_DRY: dict[str, tuple[float, float, float, float]] = {
    "cooling": (7.31e3, 0.0, 0.0, 1.23e3),
    "condensing": (1.91e3, 0.0, 0.0, 0.0),
}
# Coefficients for the PARASITIC POWER fraction (cooling-tower fan and pump
# electricity per watt of heat duty): genGEO's
# _get_parasitic_power_fraction_cooling/_condensing. Same regression shape as
# the cost coefficients above, different fitted constants.
_BAC_POWER_COEFFS_WET: dict[str, tuple[float, float, float, float]] = {
    "cooling": (1.2, 0.0, -3.79e-3, 1.95e-2),
    "condensing": (1.65, -6.24e-6, -5.03e-3, 0.0),
}
_BAC_POWER_COEFFS_DRY: dict[str, tuple[float, float, float, float]] = {
    "cooling": (7.65e-1, 0.0, 0.0, 1.28e-1),
    "condensing": (0.619, 0.0, 0.0, 0.0),
}
_TOWER_DESIGN_COEFFICIENT: dict[tuple[str, str], float] = {
    ("H2O", "CLOSED"): 1.0,
    ("H2O", "OPEN"): 0.252,
    ("CO2", "CLOSED"): 1.2,
    # No ("CO2", "OPEN"): an open tower cools water in contact with air, so a CO2 plant would need an
    # intermediate condenser between the CO2 and the tower water, which this model does not have.
    # GraphSurface rejects the combination when the config loads.
}
_Q_REF_BAC_W: float = 1.0e6
"""Reference heat duty (W) of the BAC cost regression; a tower's cost scales from it with exponent 0.8."""


def bac_regression(
    coeffs: tuple[float, float, float, float],
    dt_approach: float,
    t_ambient: float,
    dt_range: float,
) -> float:
    """Baltimore Aircoil (BAC) regression model shape, as genGEO fits it (docs/SOURCES.md#adams2020gengeo).

    Shared by the cooling-tower cost (``_BAC_COEFFS_WET``/``_DRY``) and the
    cooling-tower parasitic power fraction (``_BAC_POWER_COEFFS_WET``/``_DRY``):
    the same shape with different fitted coefficients.

    All temperature arguments are in Kelvin, like every other temperature in
    tango. There is no unit conversion at the call sites, and none should be
    added without re-verifying the fitted coefficients against reference
    output, since no original source for them is available to check the
    intended unit against.

    Args:
        coeffs: ``(a, b, c, d)`` fitted regression coefficients.
        dt_approach: Approach temperature difference (K), the surface's
            ``approach_temperature``.
        t_ambient: Ambient temperature (K), ``common.surface_temperature``.
        dt_range: Condensation temperature range (K); always
            ``DEFAULT_TEMPERATURE_RANGE_K`` today. Kept as a parameter since it
            is an independent term of the regression.

    Returns:
        The regression's dimensionless output: a cost multiplier or a
        parasitic power fraction, depending on ``coeffs``.
    """
    a, b, c, d = coeffs
    return a / dt_approach + b * t_ambient + c * t_ambient / dt_approach + d / (dt_approach + dt_range)


def tower_designs(fluid_name: str) -> frozenset[str]:
    """The cooling-tower designs (``"CLOSED"``, ``"OPEN"``) the cost model has a coefficient for with ``fluid_name``.

    Empty for a fluid the table does not list.
    """
    return frozenset(design for fluid, design in _TOWER_DESIGN_COEFFICIENT if fluid == fluid_name)


def installed_cost(primary_equipment_usd: float) -> float:
    """Installed cost ($) of plant equipment: the total-equipment, bare-erected, and installation markups.

    genGEO's markups (docs/SOURCES.md#adams2020gengeo).
    """
    total_equipment_cost = TEC_MULTIPLIER * primary_equipment_usd
    bare_erected_cost = total_equipment_cost * BEC_MARKUP
    return X_PC_SURFACE * X_IC_SURFACE * bare_erected_cost


def turbine_generator_cost(power_w: float) -> float:
    """Primary equipment cost ($) of a turbine-generator: ``0.67*PPI_T-G*(2830*kW^0.745 + 3680*kW^0.617)``.

    genGEO's correlation (docs/SOURCES.md#adams2020gengeo). The turbine fluid
    factor ``S_T`` is 1.0 (water) whatever the fluid; genGEO uses 1.2 for CO2
    (``.agent/FINDINGS.md`` F25).

    Args:
        power_w: The turbine's run-mean power (W); its magnitude is used.
    """
    w_turbine = abs(power_w)
    return 0.67 * PPI_T_G * (2830.0 * (w_turbine / 1.0e3) ** 0.745 + 3680.0 * (w_turbine / 1.0e3) ** 0.617)


def pump_cost(power_w: float) -> float:
    """Primary equipment cost ($) of a surface pump: ``PPI_Pump*1750*(1.34*kW)^0.7``, with ``1.34*kW`` in hp.

    genGEO's correlation (docs/SOURCES.md#adams2020gengeo). Its ``1750*hp^0.7``
    is the core of GETEM's pump correlation (docs/SOURCES.md#doe2016getem),
    without GETEM's 1.5 installation factor, its ``3*hp^-0.11`` term, or its
    limit of 2,000 hp per pump. The pump material factor ``S_pump`` is 1.0
    (water) whatever the fluid; genGEO uses 2.09 for a CO2 injection pump
    (``.agent/FINDINGS.md`` F25).

    Args:
        power_w: The pump's run-mean power (W); its magnitude is used.
    """
    w_pump = abs(power_w)
    return PPI_PUMP * 1750.0 * (1.34 * w_pump / 1.0e3) ** 0.7


def cooling_tower_cost(
    q_cooler_w: float,
    q_condenser_w: float,
    *,
    mode: str,
    design: str,
    fluid_name: str,
    t_ambient: float,
    dt_approach: float,
) -> float:
    """Primary equipment cost ($) of one cooling tower serving a cooler and a condenser.

    The BAC regression gives a cost per kW for cooling and for condensing; the
    tower's reference cost blends the two by the cooler's share of the heat
    duty and scales to the total duty with exponent 0.8. A tower with a
    condenser and no cooler is priced on the condensing term alone. genGEO's
    model and coefficients (docs/SOURCES.md#adams2020gengeo).

    Args:
        q_cooler_w: The cooler's run-mean heat duty (W), as a magnitude; 0 without one.
        q_condenser_w: The condenser's run-mean heat duty (W), as a magnitude; 0 without one.
        mode: ``"WET"`` or ``"DRY"``.
        design: ``"CLOSED"`` or ``"OPEN"``.
        fluid_name: The working fluid, which sets the tower design coefficient.
        t_ambient: Ambient temperature (K).
        dt_approach: Approach temperature difference (K).

    Raises:
        KeyError: The fluid and design have no tower design coefficient.
            ``GraphSurface`` rejects such a node when the config loads (see
            ``tower_designs``), so a run never gets here with one.
    """
    coeffs = _BAC_COEFFS_WET if mode == "WET" else _BAC_COEFFS_DRY
    tdc = _TOWER_DESIGN_COEFFICIENT[(fluid_name, design)]
    dt_range = DEFAULT_TEMPERATURE_RANGE_K
    f_cooling = q_cooler_w / (q_cooler_w + q_condenser_w + 1e-10)
    bac_cooling = bac_regression(coeffs["cooling"], dt_approach, t_ambient, dt_range)
    bac_condensing = bac_regression(coeffs["condensing"], dt_approach, t_ambient, dt_range)
    c_ref_bac = (
        PPI_PE
        * _Q_REF_BAC_W
        * tdc
        * (f_cooling * (bac_cooling / 1e3) + (1 - f_cooling) * (bac_condensing / 1e3))
    )
    return c_ref_bac * ((q_cooler_w + q_condenser_w) / _Q_REF_BAC_W) ** 0.8


def cooling_parasitic_power(
    q_w: float,
    *,
    condensing: bool,
    mode: str,
    t_ambient: float,
    dt_approach: float,
) -> float:
    """Electric power (W) a cooling tower's fans and pumps draw to reject a cooler's or condenser's heat.

    genGEO's BAC power-fraction regression (docs/SOURCES.md#adams2020gengeo).

    Args:
        q_w: The node's run-mean heat duty (W); its magnitude is used.
        condensing: Whether the node is a condenser (else a cooler).
        mode: ``"WET"`` or ``"DRY"``.
        t_ambient: Ambient temperature (K).
        dt_approach: Approach temperature difference (K).
    """
    coeffs = _BAC_POWER_COEFFS_WET if mode == "WET" else _BAC_POWER_COEFFS_DRY
    fraction = bac_regression(
        coeffs["condensing" if condensing else "cooling"],
        dt_approach,
        t_ambient,
        DEFAULT_TEMPERATURE_RANGE_K,
    )
    return abs(q_w) * fraction


def heat_exchanger_area_cost(area_m2: float, cost_per_m2: float, fixed_cost: float) -> float:
    """Primary equipment cost ($) of a heat exchanger sized on its area: ``PPI_HX*(a*A + b)``.

    genGEO's form (docs/SOURCES.md#adams2020gengeo); the coefficients are the
    economic config's, 0 by default, since no source for them has been chosen.

    Args:
        area_m2: Heat-transfer area (m²).
        cost_per_m2: ``a``, the cost per m² before the cost index.
        fixed_cost: ``b``, the cost per exchanger before the cost index.
    """
    return PPI_HX * (cost_per_m2 * area_m2 + fixed_cost)


def heat_exchanger_duty_cost(q_w: float, cost_per_w: float) -> float:
    """Primary equipment cost ($) of a heat exchanger sized on its heat duty: ``PPI_HX*c*|Q|``.

    TANGO's own form, linear in duty, with no published source; the
    coefficient is the economic config's, 0 by default.

    Args:
        q_w: Run-mean heat duty (W); its magnitude is used.
        cost_per_w: ``c``, the cost per W before the cost index.
    """
    return PPI_HX * cost_per_w * abs(q_w)


def surface_pipe_cost(length_m: float, diameter_m: float) -> float:
    """Installed cost ($) of the gathering pipe between the wellheads: ``X_PC*X_IC*PPI_Pipe*(2205*D^2+134)*L``.

    genGEO's correlation (docs/SOURCES.md#adams2020gengeo).
    """
    return X_PC_SURFACE * X_IC_SURFACE * PPI_PIPE * (2205.0 * diameter_m**2 + 134.0) * length_m
