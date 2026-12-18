# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The unit of measure of every field a run records.

One table for all of TANGO: a field name has the same unit wherever it
occurs, on a well, the reservoir, the surface plant or the economics. A
result object copies the units of the fields it holds from here
(``tango_core.results``), and the CSV writers put them in their column
headers (``tango_core.results_export``).

Example:
    >>> from tango_core.core.units import unit_of
    >>> unit_of("T_outlet")
    'K'
"""

from __future__ import annotations

FIELD_UNITS: dict[str, str] = {
    # Stream and fluid properties
    "T_inlet": "K",
    "T_outlet": "K",
    "T_reservoir_initial": "K",
    "P_inlet": "Pa",
    "P_outlet": "Pa",
    "P_reservoir": "Pa",
    "P_tespy_inlet": "Pa",
    "h_inlet": "J/kg",
    "h_outlet": "J/kg",
    "mass_rate": "kg/s",
    "rho": "kg/m^3",
    "mu": "Pa s",
    "velocity": "m/s",
    # Pressure changes
    "dP_pipe": "Pa",
    "delta_p_darcy": "Pa",
    "delta_p_friction": "Pa",
    "delta_p_hydrostatic": "Pa",
    "pump_delta_p": "Pa",
    # Wells and reservoir
    "Re": "-",
    "friction_factor": "-",
    "t_d": "-",
    "impedance": "Pa s/kg",
    "psi": "-",
    "gamma": "-",
    "p1": "-",
    "p2": "-",
    "p3": "-",
    "energy_extraction_rate": "W",
    "energy_extracted": "J",
    "cp_fluid": "J/(kg K)",
    "conduction_time_scale": "s",
    "dimensionless_half_spacing": "-",
    "thermal_drawdown": "K",
    "heat_extracted_watts": "W",
    "mass_rate_inlet": "kg/s",
    "mass_rate_outlet": "kg/s",
    "trial_solves": "-",
    "solve_seconds": "s",
    "accepted_steps": "-",
    "attempts": "-",
    "cut_extrapolation": "-",
    "cut_newton": "-",
    "constraint_switches": "-",
    "dt_min_proceeds": "-",
    "ever_solved": "bool",
    # Power
    "pump_power_watts": "W",
    "net_power_W": "W",
    "net_thermal_W": "W",
    # Fluid state at a point inside the surface plant (per node of its graph)
    "T": "K",
    "p": "Pa",
    "m": "kg/s",
    "h": "J/kg",
    "P": "W",  # a node's power; not a pressure, which is "p" here and "P_inlet"/"P_outlet" elsewhere
    "Q": "W",  # a node's heat flow
    "kA": "W/K",  # a heat exchanger's heat transfer coefficient times its area
    # Profiles along a numerical well, one value per axial node
    "T_cells": "K",
    "P_cells": "Pa",
    "h_cells": "J/kg",
    "rho_cells": "kg/m^3",
    "mu_cells": "Pa s",
    "u_cells": "m/s",
    # Profiles along a RAFT well, per node or per element, and RAFT's own steps
    "s_nodes": "m",
    "s_elements": "m",
    "T_nodes": "K",
    "P_nodes": "Pa",
    "h_nodes": "J/kg",
    "mass_rate_elements": "kg/s",
    "reynolds_elements": "-",
    "heat_transfer_coefficient_elements": "W/(m^2 K)",
    "dt_accepted": "s",
    # The injection history a fractured reservoir superposes, one series per step
    "injection_step_starts": "s",
    "injection_temperature_deficits": "K",
    # Economics
    "CAPEX_well": "USD",
    "CAPEX_permitting": "USD",
    "CAPEX_exploration": "USD",
    "CAPEX_surface_pipes": "USD",
    "CAPEX_surface_plant": "USD",
    "CAPEX_total": "USD",
    "LCOE": "USD/kWh",
    "specific_investment_cost": "USD/kW",
    "OPEX": "USD/yr",
    "shut_in_time": "s",
    "operating_fraction": "-",
}
"""Unit of every recorded field, keyed by field name (no component prefix).

``"-"`` marks a dimensionless quantity. ``ever_solved`` is a flag, not a
quantity; its entry ``"bool"`` is kept because the CSV header shows it.
"""


def unit_of(field_name: str) -> str:
    """The unit of ``field_name``.

    Raises:
        KeyError: No unit is defined for the field. A new history or
            economic field needs an entry in ``FIELD_UNITS`` before it can
            reach a result.
    """
    try:
        return FIELD_UNITS[field_name]
    except KeyError:
        raise KeyError(
            f"No unit is defined for the field {field_name!r}; add it to FIELD_UNITS in tango_core/core/units.py.",
        ) from None
