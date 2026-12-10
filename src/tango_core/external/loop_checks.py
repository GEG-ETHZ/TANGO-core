# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's checks of a loop model: its settings against TANGO's config, and mass conservation in a trial.

They belong to the loop, not to one model, so every loop model's wrapper uses them. The messages
they read are the subsurface-loop contract's (``tango_module_sdk.contract.subsurface_loop``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Literal, NamedTuple

from tango_core.core.specs import Common
from tango_module_sdk.contract.subsurface_loop import (
    REQUIRED_INJECTION_CONDITIONS,
    REQUIRED_PRODUCTION_CONDITIONS,
    LoopGeometry,
    LoopSettings,
    LoopTrialInputs,
    LoopTrialResult,
    WellheadValues,
)

SETTINGS_REL_TOL = 1e-9
"""Relative tolerance for a model's setting to count as TANGO's value: float noise only."""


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


def loop_settings_mismatches(
    common: Common,
    geometry: LoopGeometry,
    settings: LoopSettings,
    setting_names: Mapping[str, str] | None = None,
) -> list[str]:
    """Describe every way a loop model's settings disagree with TANGO's config; empty when they agree.

    Args:
        common: TANGO's shared site parameters.
        geometry: The loop TANGO described to the model.
        settings: What the model reported.
        setting_names: The model's own names for ``LoopSettings`` fields (see
            ``loop_site_mismatches``).

    Returns:
        One sentence fragment per disagreement, naming both values.
    """
    mismatches = loop_site_mismatches(common, settings, setting_names)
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
