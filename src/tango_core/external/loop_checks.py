# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's checks of a loop model: its settings against TANGO's config; mass and phase in a trial.

They belong to the loop, not to one model, so every loop model's wrapper uses them. The messages
they read are the subsurface-loop contract's (``tango_module_sdk.contract.subsurface_loop``).
"""

from __future__ import annotations

import functools
import math
from typing import Literal, NamedTuple

from CoolProp import CoolProp as CP

from tango_core.core.fluid_state import FluidState
from tango_core.core.specs import Common
from tango_module_sdk.contract.subsurface_loop import (
    REQUIRED_INJECTION_CONDITIONS,
    REQUIRED_PRODUCTION_CONDITIONS,
    LoopGeometry,
    LoopSettings,
    LoopTrialInputs,
    LoopTrialResult,
    SiteSetting,
    WellheadValues,
)

SETTINGS_REL_TOL = 1e-9
"""Relative tolerance for a model's setting to count as TANGO's value: float noise only."""


def loop_site_mismatches(common: Common, settings: LoopSettings) -> list[str]:
    """Describe every way a loop model's fluid, rock and initial temperature disagree with ``common``.

    Each setting is named as the model's ``setting_sources`` gives it, so the model's user knows
    which key of its config to change (RAFT: ``rock_density`` is ``material.solid.density``).

    Args:
        common: TANGO's shared site parameters.
        settings: What the model reported.

    Returns:
        One sentence fragment per disagreement, naming both values.
    """
    sources = settings.setting_sources

    def source(setting: SiteSetting) -> str:
        return sources.get(setting, setting.value)

    mismatches = []
    if settings.fluid != common.fluid_name:
        mismatches.append(
            f"{source(SiteSetting.FLUID)} {settings.fluid!r} vs common.fluid_name {common.fluid_name!r}",
        )
    site = (
        (SiteSetting.ROCK_DENSITY, settings.rock_density, "common.rock_density", common.rock_density),
        (SiteSetting.ROCK_SPECIFIC_HEAT, settings.rock_specific_heat, "common.rock_cp", common.rock_cp),
        (
            SiteSetting.ROCK_THERMAL_CONDUCTIVITY,
            settings.rock_thermal_conductivity,
            "common.rock_k",
            common.rock_k,
        ),
        (
            SiteSetting.SURFACE_TEMPERATURE,
            settings.surface_temperature,
            "common.surface_temperature",
            common.surface_temperature,
        ),
        (
            SiteSetting.THERMAL_GRADIENT,
            settings.thermal_gradient,
            "common.thermal_gradient",
            common.thermal_gradient,
        ),
    )
    mismatches += [
        f"{source(setting)} = {given:g} vs {tango_name} = {expected:g}"
        for setting, given, tango_name, expected in site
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
            f"segment lengths {list(settings.segment_lengths)} m vs the loop's "
            f"{list(geometry.segment_lengths)} m",
        )
    for wellhead, given_conditions, required in (
        ("injection", settings.injection_wellhead_conditions, REQUIRED_INJECTION_CONDITIONS),
        ("production", settings.production_wellhead_conditions, REQUIRED_PRODUCTION_CONDITIONS),
    ):
        if given_conditions != required:
            mismatches.append(
                f"the {wellhead} wellhead fixes {sorted(given_conditions)}; "
                f"the coupling needs {sorted(required)}",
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
    """Return each wellhead whose mass rate differs from the one TANGO sent; empty if the loop conserves mass.

    Each wrapper words the error itself, so its users read it in their model's terms.

    Args:
        inputs: The trial's inputs.
        result: The trial's result.
        rel_tol: Relative tolerance, which the model reports (``LoopSettings.mass_rate_rel_tol``): how
            closely its solver conserves mass.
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


@functools.cache
def critical_point(fluid: str, backend: str) -> tuple[float, float]:
    """Return ``fluid``'s critical pressure (Pa) and temperature (K)."""
    state = CP.AbstractState(backend, fluid)
    return state.trivial_keyed_output(CP.iP_critical), state.trivial_keyed_output(CP.iT_critical)


def not_liquid_reason(fluid: str, P: float, T: float, backend: str) -> str | None:
    """Say why (``P``, ``T``) is not a compressed liquid of ``fluid``; ``None`` if it is.

    For a model that represents liquid only (``LoopSettings.liquid_only``). Above the critical
    pressure the fluid cannot boil, so it counts as liquid while ``T`` is below the critical
    temperature.
    """
    P_critical, T_critical = critical_point(fluid, backend)
    if P_critical <= P:
        return "supercritical" if T_critical <= T else None
    saturation_temperature = FluidState.with_PQ(fluid, P, 0.0, backend).T
    if saturation_temperature <= T:
        return f"at or above saturation ({saturation_temperature:.6g} K)"
    return None
