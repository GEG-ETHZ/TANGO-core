# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A stand-in loop module that reports its well profile and a statistic, as a real loop module would.

``ProfiledLoop`` is the stand-in loop (``stand_in_loop.StandInBackend``) with what a module adds
on top of a trial's result: ``diagnostics()``, the fluid along the well and the module's own
numbers about the trial. Tests steer it as a module whose instances the module entry builds, through
class attributes the ``profiled_loop`` fixture in ``tests/conftest.py`` resets:

- ``failing``: every trial fails with the SDK's convergence error, as a module's solver that does
  not converge;
- ``flow_factor``: the production wellhead returns this share of the mass rate, as a model that
  loses fluid;
- ``outlet_temperature_k``: the production wellhead's temperature, as a model that overheats;
- ``reports_profile``: whether ``diagnostics()`` includes the well profile;
- ``unreadable_diagnostics``: whether ``diagnostics()`` fails, as a module that cannot read its own.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from external_model_examples import example_settings, initial_rock_temperature
from stand_in_loop import StandInBackend

from tango_module_sdk.contract.envelope import ModelConvergenceError
from tango_module_sdk.contract.subsurface_loop import (
    LoopSettings,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialResult,
    LoopWellProfile,
    ModelStatistic,
    SiteSetting,
    WellheadValues,
)

PROFILED_LOOP_NAME = "profiled_loop"
"""The name the tests register the profiled loop under, as a module's package would."""
PROFILED_LOOP_TEMPLATE = "profiled_loop.yaml"
"""The template the tests' example names; the profiled loop reads nothing from it."""
TRIAL_STEPS_STATISTIC = "internal_steps"
"""The statistic the profiled loop reports for each trial: one internal step."""
COUNT_UNIT = "-"
"""The unit of a count, as TANGO writes it in a CSV column header."""
SETTING_SOURCES = {
    SiteSetting.FLUID: "fluid.name",
    SiteSetting.ROCK_DENSITY: "rock.density",
    SiteSetting.ROCK_SPECIFIC_HEAT: "rock.specific_heat",
    SiteSetting.ROCK_THERMAL_CONDUCTIVITY: "rock.thermal_conductivity",
    SiteSetting.SURFACE_TEMPERATURE: "initial_temperature.surface",
    SiteSetting.THERMAL_GRADIENT: "initial_temperature.gradient",
}
"""Where each site setting comes from in the profiled loop's own config, so a mismatch names it."""

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WellheadPair:
    """The two wellheads of a trial's result."""

    injection: WellheadValues
    """The injection wellhead."""
    production: WellheadValues
    """The production wellhead."""


def profiled_settings() -> LoopSettings:
    """Return the example site, liquid only, each site setting named after the profiled loop's own key."""
    return example_settings().model_copy(update={"liquid_only": True, "setting_sources": SETTING_SOURCES})


class ProfiledLoop(StandInBackend):
    """The stand-in loop as a module: built on a template folder, reporting diagnostics, steered by class attributes."""

    instances: ClassVar[list[ProfiledLoop]] = []
    failing: ClassVar[bool] = False
    flow_factor: ClassVar[float] = 1.0
    outlet_temperature_k: ClassVar[float | None] = None
    reports_profile: ClassVar[bool] = True
    unreadable_diagnostics: ClassVar[bool] = False
    log_levels: ClassVar[list[int]] = []

    def __init__(self, template_dir: Path) -> None:
        """Build the stand-in for the example site; it reads nothing from ``template_dir``."""
        super().__init__(profiled_settings(), initial_rock_temperature())
        self.template_dir = template_dir
        """The template folder the module entry built it on."""
        self.committed_times: list[float] = []
        """Time (s) of every committed state, in order."""
        self.output_dir: Path | None = None
        """Where ``start`` was asked to keep the model's own files."""
        self.pending_ends: WellheadPair | None = None
        """The wellheads of the pending trial, for its well profile."""
        ProfiledLoop.instances.append(self)

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Start in ``run_dir`` and note ``output_dir``."""
        super().start(run_dir, output_dir)
        self.output_dir = output_dir

    def trial(self, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Run the stand-in's trial, then apply the class's flow factor and outlet temperature.

        Raises:
            ModelConvergenceError: ``failing`` is set.
        """
        ProfiledLoop.log_levels.append(logger.getEffectiveLevel())
        logger.debug("trial from t = %g s to %g s", t_start, t_end)
        self.pending = None
        self.pending_ends = None
        if ProfiledLoop.failing:
            raise ModelConvergenceError(
                f"The profiled loop did not converge from t = {t_start} s to {t_end} s.",
            )
        result = super().trial(t_start, t_end, inputs)
        production = result.production_wellhead.model_copy(
            update={
                "mass_rate": result.production_wellhead.mass_rate * ProfiledLoop.flow_factor,
                "temperature": ProfiledLoop.outlet_temperature_k or result.production_wellhead.temperature,
            },
        )
        self.pending_ends = WellheadPair(injection=result.injection_wellhead, production=production)
        return result.model_copy(update={"production_wellhead": production})

    def commit(self) -> None:
        """Commit the pending trial and note its time."""
        super().commit()
        self.committed_times.append(self.committed_time)

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Report the pending trial's profile, linear from wellhead to wellhead, and its one internal step.

        Raises:
            ModelConvergenceError: ``unreadable_diagnostics`` is set.
            RuntimeError: No trial is pending.
        """
        if ProfiledLoop.unreadable_diagnostics:
            raise ModelConvergenceError("The profiled loop's diagnostics could not be read.")
        if self.pending_ends is None:
            raise RuntimeError("ProfiledLoop.diagnostics() called with no trial pending.")
        statistics = {TRIAL_STEPS_STATISTIC: ModelStatistic(value=1.0, unit=COUNT_UNIT)}
        if not ProfiledLoop.reports_profile:
            return LoopTrialDiagnostics(statistics=statistics)
        return LoopTrialDiagnostics(
            well_profile=self.linear_profile(self.pending_ends),
            statistics=statistics,
        )

    def linear_profile(self, ends: WellheadPair) -> LoopWellProfile:
        """Return a profile with a node at each segment's ends, linear in distance between the wellheads."""
        corners = [0.0]
        for length in self.settings.segment_lengths:
            corners.append(corners[-1] + length)
        fractions = [distance / corners[-1] for distance in corners]
        return LoopWellProfile(
            distance=tuple(corners),
            pressure=tuple(
                ends.injection.pressure + f * (ends.production.pressure - ends.injection.pressure)
                for f in fractions
            ),
            temperature=tuple(
                ends.injection.temperature + f * (ends.production.temperature - ends.injection.temperature)
                for f in fractions
            ),
        )


def reset_profiled_loop() -> type[ProfiledLoop]:
    """Return ``ProfiledLoop`` with no instances and every switch at its default."""
    ProfiledLoop.instances = []
    ProfiledLoop.failing = False
    ProfiledLoop.flow_factor = 1.0
    ProfiledLoop.outlet_temperature_k = None
    ProfiledLoop.reports_profile = True
    ProfiledLoop.unreadable_diagnostics = False
    ProfiledLoop.log_levels = []
    return ProfiledLoop
