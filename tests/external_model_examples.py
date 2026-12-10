# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Example site, geometry and inputs shared by the external-model tests, taken from the RAFT example.

Both the stand-in loop and RAFT describe the same site here, so one set of
tests can run against either. The loop's messages are imported inside the
functions, so a test that needs only today's ``RaftWrapper`` runs before
they exist.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.specs import Common
from tango_core.external.modules_file import InProcessModule, ModulesFile, RunMode

if TYPE_CHECKING:
    from tango_module_sdk.contract.subsurface_loop import LoopSettings, LoopSetup, LoopTrialInputs

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_CONFIG = ROOT / "templates" / "AGS_ORC_electric_raft.yml"
"""The RAFT example, whose site and loop geometry every external-model test uses."""

ONE_YEAR = YEAR_TO_SECOND
"""Length of one trial (s)."""
INJECTION_MASS_RATE = 30.0
"""Mass rate into the loop (kg/s), the example's ``sim_config.mass_rate``."""
INJECTION_TEMPERATURE = 323.15
"""Temperature of the injected fluid (K)."""
INJECTION_PRESSURE_GUESS = 1.5e6
"""Pressure of the inlet stream (Pa), the example's starting guess for the injection pressure."""
PRODUCTION_PRESSURE = 7.0e6
"""Pressure the loop delivers at the production wellhead (Pa), the example's ``target_extraction_pressure``."""
MASS_RATE_REL_TOL = 1e-9
"""How closely a model of the example conserves mass, as it reports it: float noise only."""


def example_config() -> dict[str, Any]:
    """Return the RAFT example config, as parsed from its YAML file."""
    config: dict[str, Any] = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    return config


def example_common() -> Common:
    """Return the example's shared site parameters."""
    return Common(**example_config()["common"])


def example_geometry_kwargs() -> dict[str, float]:
    """Return the example loop's geometry as keyword arguments (m); the production well is as deep as the injection well."""
    subsurface = example_config()["components"]["grouped_subsurface"]
    injection = subsurface["injection_well"]
    return {
        "injection_length": float(injection["well_length"]),
        "horizontal_length": float(subsurface["horizontal_well"]["well_length"]),
        "production_length": float(injection["well_length"]),
        "diameter": float(injection["diameter"]),
        "pipe_roughness": float(injection["pipe_roughness"]),
    }


def example_template() -> str:
    """Return the example's module template, as its scenario names it."""
    template: str = example_config()["components"]["grouped_subsurface"]["template"]
    return template


def in_process_modules(module_name: str, template_dir: Path) -> ModulesFile:
    """Return a modules file that runs ``module_name`` in TANGO's process on ``template_dir``."""
    return ModulesFile({module_name: InProcessModule(run=RunMode.IN_PROCESS, template_dir=template_dir)})


def example_setup() -> LoopSetup:
    """Return the loop's setup message for the example: its module template and the loop's geometry."""
    from tango_module_sdk.contract.subsurface_loop import LoopGeometry, LoopSetup  # noqa: PLC0415

    return LoopSetup(template=example_template(), geometry=LoopGeometry(**example_geometry_kwargs()))


def example_settings() -> LoopSettings:
    """Return the settings a model of the example site reports: the example's site and loop, and the loop's conditions."""
    from tango_module_sdk.contract.subsurface_loop import LoopSettings, WellheadCondition  # noqa: PLC0415

    common = example_common()
    geometry = example_geometry_kwargs()
    return LoopSettings(
        fluid=common.fluid_name,
        rock_density=common.rock_density,
        rock_specific_heat=common.rock_cp,
        rock_thermal_conductivity=common.rock_k,
        surface_temperature=common.surface_temperature,
        thermal_gradient=common.thermal_gradient,
        segment_lengths=(
            geometry["injection_length"],
            geometry["horizontal_length"],
            geometry["production_length"],
        ),
        injection_wellhead_conditions=frozenset({WellheadCondition.MASS_RATE, WellheadCondition.TEMPERATURE}),
        production_wellhead_conditions=frozenset({WellheadCondition.PRESSURE}),
        mass_rate_rel_tol=MASS_RATE_REL_TOL,
    )


def example_trial_inputs(temperature: float = INJECTION_TEMPERATURE) -> LoopTrialInputs:
    """Return one trial's inputs: the example's mass rate, ``temperature`` (K) and production pressure."""
    from tango_module_sdk.contract.subsurface_loop import (  # noqa: PLC0415
        InjectionWellheadInputs,
        LoopTrialInputs,
        ProductionWellheadInputs,
    )

    return LoopTrialInputs(
        injection_wellhead=InjectionWellheadInputs(mass_rate=INJECTION_MASS_RATE, temperature=temperature),
        production_wellhead=ProductionWellheadInputs(pressure=PRODUCTION_PRESSURE),
    )


def initial_rock_temperature() -> float:
    """Return the undisturbed rock temperature at the loop's depth (K)."""
    common = example_common()
    return (
        common.surface_temperature + common.thermal_gradient * example_geometry_kwargs()["injection_length"]
    )
