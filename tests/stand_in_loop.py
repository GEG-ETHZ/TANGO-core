# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A stand-in subsurface loop that implements ``ModelBackend``, for tests of the external-model base class.

The loop exchanges heat with one lumped rock volume. A trial computes the
outlet from the committed rock temperature; a commit cools the rock by the
heat the committed trial extracted. Its state therefore carries over from
one step to the next, so tests can tell a repeated trial from a committed
one, which a model that only echoes its inputs cannot.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from tango_core.core.errors import ConvergenceError
from tango_module_sdk.contract.subsurface_loop import (
    LoopSettings,
    LoopSetup,
    LoopTrialInputs,
    LoopTrialResult,
    WellheadValues,
)

FLUID_SPECIFIC_HEAT = 4200.0
"""Specific heat capacity of the stand-in's fluid (J/(kg K))."""
ROCK_HEAT_CAPACITY = 5.0e15
"""Heat capacity of the lumped rock volume (J/K)."""
WELL_TO_ROCK_CONDUCTANCE = 9.0e4
"""Thermal conductance between the loop and the rock (W/K)."""
LOOP_PRESSURE_LOSS = 1.0e6
"""Pressure the fluid loses between the injection and the production wellhead (Pa)."""
TIME_REL_TOL = 1e-12
"""Relative tolerance for a trial's start to count as the committed time, as in RAFT's coupling API."""


@dataclass(frozen=True)
class PendingTrial:
    """A successful trial that has not been committed."""

    t_end: float
    """End time of the trial (s)."""
    rock_temperature: float
    """Rock temperature (K) at ``t_end`` if this trial is committed."""


class StandInBackend:
    """A stateful stand-in loop, reached in process. Implements ``ModelBackend`` for the loop's messages."""

    def __init__(self, settings: LoopSettings, rock_temperature: float) -> None:
        """Hold the settings the stand-in reports and the rock's initial temperature (K)."""
        self.settings = settings
        """What ``describe`` reports: the stand-in's own configuration."""
        self.rock_temperature = rock_temperature
        """Rock temperature (K) of the committed state."""
        self.committed_time = 0.0
        """Time (s) of the committed state."""
        self.setup: LoopSetup | None = None
        """The setup ``describe`` received."""
        self.run_dir: Path | None = None
        """The run directory ``start`` received."""
        self.started = False
        """Whether ``start`` has run."""
        self.fail = False
        """While ``True``, every trial fails, as a model whose solver does not converge."""
        self.trial_starts: list[float] = []
        """Start time (s) of every successful trial, in order."""
        self.pending: PendingTrial | None = None
        """The last successful trial, until it is committed or replaced."""

    def describe(self, setup: LoopSetup) -> LoopSettings:
        """Report the stand-in's settings; starts nothing."""
        self.setup = setup
        return self.settings

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Start the stand-in in ``run_dir``; it writes no files, so ``output_dir`` is not used."""
        del output_dir
        self.run_dir = run_dir
        self.started = True

    def trial(self, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Run one trial from the committed state over ``[t_start, t_end]``.

        Raises:
            RuntimeError: The stand-in has not started, or ``t_start`` is not
                the committed time.
            ConvergenceError: ``fail`` is set.
        """
        if not self.started:
            raise RuntimeError("StandInBackend.trial() called before start().")
        if not math.isclose(t_start, self.committed_time, rel_tol=TIME_REL_TOL, abs_tol=0.0):
            raise RuntimeError(
                f"A trial must start at the committed time {self.committed_time}, not {t_start}.",
            )
        self.pending = None
        if self.fail:
            raise ConvergenceError(f"The stand-in loop failed between t = {t_start:.6g} s and {t_end:.6g} s.")
        inlet = inputs.injection_wellhead
        effectiveness = 1.0 - math.exp(-WELL_TO_ROCK_CONDUCTANCE / (inlet.mass_rate * FLUID_SPECIFIC_HEAT))
        outlet_temperature = inlet.temperature + effectiveness * (self.rock_temperature - inlet.temperature)
        heat_extracted_rate = inlet.mass_rate * FLUID_SPECIFIC_HEAT * (outlet_temperature - inlet.temperature)
        cooled_rock_temperature = (
            self.rock_temperature - heat_extracted_rate * (t_end - t_start) / ROCK_HEAT_CAPACITY
        )
        self.trial_starts.append(t_start)
        self.pending = PendingTrial(t_end=t_end, rock_temperature=cooled_rock_temperature)
        production_pressure = inputs.production_wellhead.pressure
        return LoopTrialResult(
            injection_wellhead=WellheadValues(
                pressure=production_pressure + LOOP_PRESSURE_LOSS,
                temperature=inlet.temperature,
                mass_rate=inlet.mass_rate,
            ),
            production_wellhead=WellheadValues(
                pressure=production_pressure,
                temperature=outlet_temperature,
                mass_rate=inlet.mass_rate,
            ),
        )

    def commit(self) -> None:
        """Commit the last successful trial.

        Raises:
            RuntimeError: No trial is pending.
        """
        if self.pending is None:
            raise RuntimeError("StandInBackend.commit() called with no trial to commit.")
        self.committed_time = self.pending.t_end
        self.rock_temperature = self.pending.rock_temperature
        self.pending = None
