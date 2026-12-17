# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Multi-objective optimization of the CO2 EGS direct-turbine electric example.

Searches mass flow rate, injection pressure, injection and production well
diameters, surface pipe diameter, and CO2 condensing pressure with NSGA2 to
minimize LCOE and maximize mean net electric power. Production temperature,
specific investment cost, OPEX, and the years the plant operated before a
shut-in are reporting-only read-outs. A design shut in before
``--min-operating-years`` (default 3) is infeasible.

Not tuned: nothing else in the plant.

``target_extraction_pressure`` is left out: it is read only by pump-bearing
production wells, and this config's production wells have no pump, so the value
is inert.

The injection policy is forced to ``manual-fracking-check``: the ``auto-*``
policies solve for mass flow rate or injection pressure on every pass, which
would fight the optimizer over the same variables, and the fracking check
rejects designs that would fracture the reservoir.

The ``ParamSpec``/``ObjectiveSpec`` factories are defined here, not in
``pymoo_api.py``, which stays generic (see ``ParamSpec``'s docstring); the CLI,
baseline, search, and plots come from ``tango_core.pymoo_api.OptApp``.

Usage: ``dvc repro`` from this directory (or ``just slurm
opt_CO2_EGS_electric`` on Euler) runs the ``optimize`` and ``plot`` stages in
``dvc.yaml``. Running this script directly with ``uv run python
opt_CO2_EGS_electric.py`` also works but bypasses DVC's tracking.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.policies import InjectionPolicy
from tango_core.pymoo_api import ConstraintSpec, ObjectiveScatter, ObjectiveSpec, OptApp, ParamSpec
from tango_core.workflows.workflow import Workflow

HERE = Path(__file__).parent


# ---------------------------------------------------------------------------
# Decision variables
# ---------------------------------------------------------------------------


@dataclass
class _PathsApply:
    """Picklable ``ParamSpec.apply`` that sets one value at several config paths.

    A module-level dataclass rather than a closure, so it pickles for
    ``n_processes > 1``. ``read`` returns the value at the first path.
    """

    paths: tuple[tuple[str, ...], ...]

    def __call__(self, cfg: dict[str, Any], value: float) -> dict[str, Any]:
        for path in self.paths:
            target = cfg
            for key in path[:-1]:
                target = target[key]
            if path[-1] not in target:
                raise KeyError(f"config has no {'.'.join(path)} to set (typo in this param's path?)")
            target[path[-1]] = float(value)
        return cfg

    def read(self, cfg: dict[str, Any]) -> float:
        value: Any = cfg
        for key in self.paths[0]:
            value = value[key]
        return float(value)


def _param(name: str, bounds: tuple[float, float], *paths: str) -> ParamSpec:
    """``ParamSpec`` setting ``name`` at each dotted config path in ``paths``."""
    return ParamSpec(name=name, apply=_PathsApply(tuple(tuple(p.split(".")) for p in paths)), bounds=bounds)


@dataclass
class _WellDiameterApply:
    """Picklable ``ParamSpec.apply`` for a wellbore diameter, set on every well segment in ``wells``.

    The fractured (``gringarten``) reservoir does not depend on well
    diameter: its fracture flow has no near-wellbore term.
    """

    wells: tuple[str, ...]

    def __call__(self, cfg: dict[str, Any], value: float) -> dict[str, Any]:
        components = cfg["components"]
        for well in self.wells:
            components[well]["diameter"] = float(value)
        return cfg

    def read(self, cfg: dict[str, Any]) -> float:
        return float(cfg["components"][self.wells[0]]["diameter"])


DEFAULT_BOUNDS: dict[str, tuple[float, float]] = {
    # Up to 150 kg/s: no CO2 storage well is reported injecting more than about
    # 100 kg/s. With a 200 kg/s cap the whole front sat on the cap, every design
    # on it shut in after 11 of 25 years (.agent/FINDINGS.md F37).
    "mass_rate_kg_per_s": (20.0, 150.0),
    "injection_pressure_Pa": (5000000.0, 12000000.0),
    # About the inner diameter of the 7 in. production casing Fervo drill (0.1525 m,
    # Norbeck et al. 2023) and of high-rate offshore CO2 storage wells (~0.16 m), with
    # some room above. Wider wells were picked when they could (0.28-0.37 m), which
    # cost more and carry flows no well is reported to (.agent/FINDINGS.md F37).
    "injection_well_diameter_m": (0.15, 0.2),
    "production_well_diameter_m": (0.15, 0.2),
    "surface_pipe_diameter_m": (0.2, 0.75),
    # Lower bound: the pressure at which 3 K subcooled CO2 (the config's
    # subcooling_K, set so the condensate entering the injection well keeps a
    # 5% margin to saturation) reaches the site's cooling limit (lower fails
    # CoolingLimitError). Upper bound stays below CO2's 7.38 MPa critical
    # pressure.
    "condensing_pressure_MPa": (5.87, 7.0),
}


def param_specs(bounds: dict[str, tuple[float, float]]) -> list[ParamSpec]:
    """Decision variables.

    - ``production_well_diameter_m`` sets both production well sections
      together: ``DoubletEconomicComponent`` costs them as one well and
      requires one diameter.
    - ``surface_pipe_diameter_m`` sets both the surface pipe's friction
      pressure drop and its cost.
    - ``condensing_pressure_MPa`` sets the turbine's exhaust and the
      condenser's outlet together, since the turbine expands straight to the
      condensing pressure.
    """
    return [
        _param("mass_rate_kg_per_s", bounds["mass_rate_kg_per_s"], "sim_config.mass_rate"),
        _param(
            "injection_pressure_Pa",
            bounds["injection_pressure_Pa"],
            "components.surface.injection_pressure",
        ),
        ParamSpec(
            name="injection_well_diameter_m",
            apply=_WellDiameterApply(("injection_well",)),
            bounds=bounds["injection_well_diameter_m"],
        ),
        ParamSpec(
            name="production_well_diameter_m",
            apply=_WellDiameterApply(("production_well_lower", "production_well_upper")),
            bounds=bounds["production_well_diameter_m"],
        ),
        _param(
            "surface_pipe_diameter_m",
            bounds["surface_pipe_diameter_m"],
            "components.surface.pipe_diameter",
        ),
        _param(
            "condensing_pressure_MPa",
            bounds["condensing_pressure_MPa"],
            "components.surface.power_plant.nodes.turbine.p_out_megapascals",
            "components.surface.power_plant.nodes.condenser.p_out_megapascals",
        ),
    ]


# ---------------------------------------------------------------------------
# Objectives and reports
# ---------------------------------------------------------------------------


@dataclass
class _EconomicStateEvaluate:
    """Picklable ``ObjectiveSpec.evaluate`` reading one ``economic.state`` value."""

    key: str

    def __call__(self, wf: Workflow) -> float:
        return float(wf.to_dict()["economic"]["state"][self.key])


@dataclass
class _NegativeMeanPowerEvaluate:
    """Picklable ``ObjectiveSpec.evaluate``: ``-`` the run's mean net electric power (W).

    ``economic.state.net_power_W``: the surface plant's net output minus the
    cooling/condensing parasitics and any downhole production pump, the same
    net power LCOE divides by, so the two objectives agree on what a design
    produces.
    """

    def __call__(self, wf: Workflow) -> float:
        return -float(wf.to_dict()["economic"]["state"]["net_power_W"])


@dataclass
class _NegativeProductionTemperatureEvaluate:
    """Picklable ``ObjectiveSpec.evaluate``: ``-`` final production-well outlet temperature (degC).

    The final timestep, not a run average: it's the longest-run outlet
    temperature the plant has to keep working with.
    """

    def __call__(self, wf: Workflow) -> float:
        t_outlet_k: list[float] = wf._orchestrator.components["production_well_upper"].history.T_outlet
        return -(t_outlet_k[-1] - 273.15)


MIN_OPERATING_YEARS = 3.0
"""Shortest operating life (years) a design may have before it is shut in (``Workflow.shut_in``)."""


def _operating_years(wf: Workflow) -> float:
    """Years the plant operated: up to its shut-in, or the whole lifetime if it ran to the end."""
    shut_in = wf.shut_in
    end = shut_in.time if shut_in is not None else wf._sim_config.end
    return end / YEAR_TO_SECOND


@dataclass
class _OperatingYearsEvaluate:
    """Picklable ``ObjectiveSpec.evaluate``: the years the plant operated (see ``_operating_years``)."""

    def __call__(self, wf: Workflow) -> float:
        return _operating_years(wf)


@dataclass
class _OperatingLifeConstraintEvaluate:
    """Picklable ``ConstraintSpec.evaluate``: years short of ``min_years`` (``<= 0`` is satisfied).

    A plant shut in after a year or two is not a plant anyone would build,
    however low its levelized cost over those years (.agent/FINDINGS.md
    F37). A violation magnitude rather than a flat sign, so NSGA2 can climb
    back toward feasibility (see ``ConstraintSpec``).
    """

    min_years: float

    def __call__(self, wf: Workflow) -> float:
        return self.min_years - _operating_years(wf)


def constraint_specs(args: argparse.Namespace) -> list[ConstraintSpec]:
    """The minimum operating life, at ``--min-operating-years``."""
    return [
        ConstraintSpec(
            name="operating_life_constraint",
            evaluate=_OperatingLifeConstraintEvaluate(args.min_operating_years),
        ),
    ]


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """``--min-operating-years``."""
    parser.add_argument(
        "--min-operating-years",
        type=float,
        default=MIN_OPERATING_YEARS,
        help=(
            f"Shortest operating life (years, default {MIN_OPERATING_YEARS}) before a shut-in; a design "
            "shut in sooner is infeasible."
        ),
    )


# Mean rather than total energy: the economic component's mean is time-weighted
# over a fixed project lifetime, so the two carry the same optimization signal,
# and a mean in W is easier to read.
OBJECTIVES = [
    ObjectiveSpec(name="LCOE", evaluate=_EconomicStateEvaluate("LCOE")),
    ObjectiveSpec(name="negative_mean_power_W", evaluate=_NegativeMeanPowerEvaluate()),
]
REPORTS = [
    ObjectiveSpec(
        name="negative_production_temperature_C",
        evaluate=_NegativeProductionTemperatureEvaluate(),
    ),
    ObjectiveSpec(
        name="specific_investment_cost",
        evaluate=_EconomicStateEvaluate("specific_investment_cost"),
    ),
    ObjectiveSpec(name="OPEX", evaluate=_EconomicStateEvaluate("OPEX")),
    ObjectiveSpec(name="operating_years", evaluate=_OperatingYearsEvaluate()),
]

APP = OptApp(
    title="CO2_EGS_electric",
    description="Multi-objective optimization of the CO2 EGS direct-turbine electric example.",
    config_path=HERE.parents[1] / "templates" / "CO2_EGS_electric.yml",
    app_dir=HERE,
    injection_mode=InjectionPolicy.MANUAL_FRACKING_CHECK,
    default_bounds=DEFAULT_BOUNDS,
    param_factory=param_specs,
    objective_specs=OBJECTIVES,
    report_specs=REPORTS,
    constraint_factory=constraint_specs,
    configure_parser=add_arguments,
    display_rename={
        "negative_mean_power_W": "mean_power_W",
        "negative_production_temperature_C": "production_temperature_C",
    },
    column_labels={
        "mass_rate_kg_per_s": "par:mass_rate [kg/s]",
        "injection_pressure_Pa": "par:injection_pressure [Pa]",
        "injection_well_diameter_m": "par:injection_well_diameter [m]",
        "production_well_diameter_m": "par:production_well_diameter [m]",
        "surface_pipe_diameter_m": "par:surface_pipe_diameter [m]",
        "condensing_pressure_MPa": "par:condensing_pressure [MPa]",
        "LCOE": "obj:LCOE [$/kWh]",
        "mean_power_W": "obj:mean_power [W]",
        "production_temperature_C": "rep:production_temperature [°C]",
        "specific_investment_cost": "rep:specific_investment_cost [$/kW]",
        "OPEX": "rep:OPEX [$/yr]",
        "operating_years": "rep:operating_years [yr]",
        "ideal_distance": "ideal_distance [normalized, 0 = ideal corner]",
    },
    scatter=ObjectiveScatter(
        x_col="LCOE",
        x_label="LCOE ($/kWh)",
        y_col="mean_power_W",
        y_label="Mean net electric power (MW)",
        y_scale=1.0e-6,
        color_col="production_temperature_C",
    ),
)

if __name__ == "__main__":
    APP.main()
