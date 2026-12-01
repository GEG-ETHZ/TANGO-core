# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Messages of the subsurface loop: what TANGO and a loop model exchange, in the model's terms.

A loop model (RAFT today) is told the loop's geometry, reports its own
settings, and runs trials. TANGO sends the mass rate and temperature at the
injection wellhead and the pressure at the production wellhead; the model
returns the pressure, temperature and mass rate at both wellheads.

Every message is a frozen pydantic model in SI units that rejects
non-finite numbers, so a value cannot change or turn into NaN between the
model and TANGO's checks, and the messages' JSON Schema can describe the
same exchange over HTTP. Enthalpy never appears: the wrapper converts
between enthalpy and temperature with TANGO's own fluid properties.

The two checks at the end compare what a loop model reports with what
TANGO expects. They belong to the loop, not to one model, so every loop
model's wrapper uses them.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from enum import StrEnum
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from tango_core.core.specs import Common

MESSAGE_CONFIG = ConfigDict(frozen=True, allow_inf_nan=False, extra="forbid", use_attribute_docstrings=True)
"""Configuration shared by every loop message: frozen, finite, no unknown fields, field docstrings in the schema."""

SETTINGS_REL_TOL = 1e-9
"""Relative tolerance for a model's setting to count as TANGO's value: float noise only."""


class WellheadCondition(StrEnum):
    """A quantity a loop model holds fixed at a wellhead, as TANGO tells it to."""

    MASS_RATE = "mass_rate"
    TEMPERATURE = "temperature"
    PRESSURE = "pressure"


REQUIRED_INJECTION_CONDITIONS = frozenset({WellheadCondition.MASS_RATE, WellheadCondition.TEMPERATURE})
"""What the coupling fixes at the injection wellhead: TANGO sets the loop's mass rate and injection temperature."""
REQUIRED_PRODUCTION_CONDITIONS = frozenset({WellheadCondition.PRESSURE})
"""What the coupling fixes at the production wellhead: the pressure the surface plant needs."""


class LoopGeometry(BaseModel):
    """The loop TANGO describes to the model: three well segments with one diameter and roughness."""

    model_config = MESSAGE_CONFIG

    injection_length: float = Field(gt=0)
    """Length of the vertical injection well (m)."""
    horizontal_length: float = Field(gt=0)
    """Length of the horizontal well (m)."""
    production_length: float = Field(gt=0)
    """Length of the vertical production well (m)."""
    diameter: float = Field(gt=0)
    """Inner diameter (m), the same along the whole loop."""
    pipe_roughness: float = Field(gt=0)
    """Absolute wall roughness (m), the same along the whole loop."""

    @property
    def segment_lengths(self) -> tuple[float, float, float]:
        """The three segment lengths (m), in flow order."""
        return (self.injection_length, self.horizontal_length, self.production_length)


class LoopSettings(BaseModel):
    """What a loop model reports about its own setup, for TANGO to compare with its config."""

    model_config = MESSAGE_CONFIG

    fluid: str
    """The fluid, by TANGO's name (``common.fluid_name``)."""
    rock_density: float
    """Rock density (kg/m3)."""
    rock_specific_heat: float
    """Rock specific heat capacity (J/(kg K))."""
    rock_thermal_conductivity: float
    """Rock thermal conductivity (W/(m K))."""
    surface_temperature: float
    """Undisturbed temperature at the surface (K), the top of the initial temperature profile."""
    thermal_gradient: float
    """Geothermal gradient of the initial temperature profile (K/m)."""
    segment_lengths: tuple[float, float, float]
    """Lengths (m) of the injection, horizontal and production segments the model is built for."""
    injection_wellhead_conditions: frozenset[WellheadCondition]
    """What the model holds fixed at the injection wellhead."""
    production_wellhead_conditions: frozenset[WellheadCondition]
    """What the model holds fixed at the production wellhead."""


class InjectionWellheadInputs(BaseModel):
    """What TANGO fixes at the injection wellhead for one trial."""

    model_config = MESSAGE_CONFIG

    mass_rate: float
    """Mass rate into the loop (kg/s)."""
    temperature: float = Field(gt=0)
    """Temperature of the injected fluid (K)."""


class ProductionWellheadInputs(BaseModel):
    """What TANGO fixes at the production wellhead for one trial."""

    model_config = MESSAGE_CONFIG

    pressure: float = Field(gt=0)
    """Pressure the loop delivers at the production wellhead (Pa)."""


class LoopTrialInputs(BaseModel):
    """The inputs of one trial."""

    model_config = MESSAGE_CONFIG

    injection_wellhead: InjectionWellheadInputs
    """What TANGO fixes where the fluid enters the loop."""
    production_wellhead: ProductionWellheadInputs
    """What TANGO fixes where the fluid leaves the loop."""


class WellheadValues(BaseModel):
    """The state of the fluid at one wellhead at the end of a trial."""

    model_config = MESSAGE_CONFIG

    pressure: float = Field(gt=0)
    """Pressure (Pa)."""
    temperature: float = Field(gt=0)
    """Temperature (K)."""
    mass_rate: float
    """Mass rate in the direction of flow (kg/s): into the loop at the injection wellhead, out at the production wellhead."""


class LoopTrialResult(BaseModel):
    """The result of one trial."""

    model_config = MESSAGE_CONFIG

    injection_wellhead: WellheadValues
    """The fluid entering the loop; its pressure is the injection pressure the surface plant delivers."""
    production_wellhead: WellheadValues
    """The fluid leaving the loop."""


def loop_site_mismatches(
    common: Common,
    settings: LoopSettings,
    setting_names: Mapping[str, str] | None = None,
) -> list[str]:
    """Describe every way a loop model's fluid, rock and initial temperature disagree with ``common``.

    Args:
        common: TANGO's shared site parameters.
        settings: What the model reported.
        setting_names: The model's own name for a ``LoopSettings`` field, used in the
            description so its user knows which key to change (RAFT: ``"rock_density"``
            is ``"material.solid.density"``). A field not in it keeps its own name.

    Returns:
        One sentence fragment per disagreement, naming both values.
    """
    names = setting_names or {}
    mismatches = []
    if settings.fluid != common.fluid_name:
        mismatches.append(
            f"{names.get('fluid', 'fluid')} {settings.fluid!r} vs common.fluid_name {common.fluid_name!r}",
        )
    site = (
        ("rock_density", settings.rock_density, "common.rock_density", common.rock_density),
        ("rock_specific_heat", settings.rock_specific_heat, "common.rock_cp", common.rock_cp),
        ("rock_thermal_conductivity", settings.rock_thermal_conductivity, "common.rock_k", common.rock_k),
        (
            "surface_temperature",
            settings.surface_temperature,
            "common.surface_temperature",
            common.surface_temperature,
        ),
        ("thermal_gradient", settings.thermal_gradient, "common.thermal_gradient", common.thermal_gradient),
    )
    mismatches += [
        f"{names.get(field, field)} = {given:g} vs {tango_name} = {expected:g}"
        for field, given, tango_name, expected in site
        if not math.isclose(given, expected, rel_tol=SETTINGS_REL_TOL)
    ]
    return mismatches


def loop_settings_mismatches(common: Common, geometry: LoopGeometry, settings: LoopSettings) -> list[str]:
    """Describe every way a loop model's settings disagree with TANGO's config; empty when they agree.

    Args:
        common: TANGO's shared site parameters.
        geometry: The loop TANGO described to the model.
        settings: What the model reported.

    Returns:
        One sentence fragment per disagreement, naming both values.
    """
    mismatches = loop_site_mismatches(common, settings)
    if not all(
        math.isclose(given, expected, rel_tol=SETTINGS_REL_TOL)
        for given, expected in zip(settings.segment_lengths, geometry.segment_lengths, strict=True)
    ):
        mismatches.append(
            f"segment lengths {list(settings.segment_lengths)} m vs the loop's {list(geometry.segment_lengths)} m",
        )
    for wellhead, given_conditions, required in (
        ("injection", settings.injection_wellhead_conditions, REQUIRED_INJECTION_CONDITIONS),
        ("production", settings.production_wellhead_conditions, REQUIRED_PRODUCTION_CONDITIONS),
    ):
        if given_conditions != required:
            mismatches.append(
                f"the {wellhead} wellhead fixes {sorted(given_conditions)}; the coupling needs {sorted(required)}",
            )
    return mismatches


class MassRateMismatch(NamedTuple):
    """A wellhead whose mass rate differs from the one TANGO sent."""

    wellhead: Literal["injection", "production"]
    """Which wellhead."""
    mass_rate: float
    """The mass rate the model returned there (kg/s)."""


def loop_mass_rate_mismatches(
    inputs: LoopTrialInputs,
    result: LoopTrialResult,
    rel_tol: float,
) -> list[MassRateMismatch]:
    """Return each wellhead whose mass rate differs from the one TANGO sent; empty when the loop conserves mass.

    Each wrapper words the error itself, so its users read it in their model's terms.

    Args:
        inputs: The trial's inputs.
        result: The trial's result.
        rel_tol: Relative tolerance, which comes from the model: how closely its solver conserves mass.
    """
    sent = inputs.injection_wellhead.mass_rate
    ends: tuple[tuple[Literal["injection", "production"], WellheadValues], ...] = (
        ("injection", result.injection_wellhead),
        ("production", result.production_wellhead),
    )
    return [
        MassRateMismatch(wellhead, values.mass_rate)
        for wellhead, values in ends
        if not math.isclose(values.mass_rate, sent, rel_tol=rel_tol)
    ]
