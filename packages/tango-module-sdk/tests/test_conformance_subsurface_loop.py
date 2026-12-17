# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The subsurface-loop module check passes a loop that keeps the contract and names what another breaks."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest

from tango_module_sdk.conformance import ConformanceError, LoopCase, check_subsurface_loop_module
from tango_module_sdk.contract.subsurface_loop import (
    REQUIRED_INJECTION_CONDITIONS,
    REQUIRED_PRODUCTION_CONDITIONS,
    InjectionWellheadInputs,
    LoopGeometry,
    LoopSettings,
    LoopSetup,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialResult,
    ModelStatistic,
    ProductionWellheadInputs,
    WellheadValues,
)
from tango_module_sdk.modules import SubsurfaceLoopModule

ONE_YEAR_S = 365.25 * 24 * 3600.0
"""One step of the case (s)."""
INITIAL_TEMPERATURE_K = 400.0
"""The tank's temperature before its first commit (K)."""
INJECTION_PRESSURE_RISE_PA = 1.0e5
"""How much higher the tank reports the injection pressure than the production one (Pa)."""


def trial_inputs(injection_temperature_k: float) -> LoopTrialInputs:
    """Return a trial's inputs at ``injection_temperature_k``: 30 kg/s, 20 bar at production."""
    return LoopTrialInputs(
        injection_wellhead=InjectionWellheadInputs(mass_rate=30.0, temperature=injection_temperature_k),
        production_wellhead=ProductionWellheadInputs(pressure=20.0e5),
    )


CASE = LoopCase(
    setup=LoopSetup(
        template="tank.yaml",
        geometry=LoopGeometry(
            injection_length=3000.0,
            horizontal_length=2000.0,
            production_length=3000.0,
            diameter=0.2,
            pipe_roughness=4.5e-5,
        ),
    ),
    inputs=trial_inputs(320.0),
    other_inputs=trial_inputs(350.0),
    step_s=ONE_YEAR_S,
)
"""The case every check here runs."""


class TankLoop:
    """A loop that keeps the contract: a tank whose outlet mixes its committed temperature with the inflow."""

    def __init__(self, template_dir: Path) -> None:
        """Start at ``INITIAL_TEMPERATURE_K``; the tank reads no template."""
        del template_dir
        self.committed_k = INITIAL_TEMPERATURE_K
        self.pending_k: float | None = None

    def describe(self, setup: LoopSetup) -> LoopSettings:
        """Report a granite site and the geometry it was given."""
        return LoopSettings(
            fluid="H2O",
            rock_density=2650.0,
            rock_specific_heat=1000.0,
            rock_thermal_conductivity=2.5,
            surface_temperature=283.15,
            thermal_gradient=0.03,
            segment_lengths=setup.geometry.segment_lengths,
            injection_wellhead_conditions=REQUIRED_INJECTION_CONDITIONS,
            production_wellhead_conditions=REQUIRED_PRODUCTION_CONDITIONS,
            mass_rate_rel_tol=1e-6,
        )

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Need nothing on disk."""
        del run_dir, output_dir

    def trial(self, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Mix the committed temperature with the inflow, from the committed state."""
        del t_start, t_end
        outlet_k = self.outlet_k(inputs)
        self.keep_trial(outlet_k)
        injection = inputs.injection_wellhead
        production_pressure = inputs.production_wellhead.pressure
        return LoopTrialResult(
            injection_wellhead=WellheadValues(
                pressure=production_pressure + INJECTION_PRESSURE_RISE_PA,
                temperature=injection.temperature,
                mass_rate=injection.mass_rate,
            ),
            production_wellhead=WellheadValues(
                pressure=production_pressure,
                temperature=outlet_k,
                mass_rate=injection.mass_rate,
            ),
        )

    def outlet_k(self, inputs: LoopTrialInputs) -> float:
        """Return the outlet temperature (K) of a trial with ``inputs``."""
        return (self.committed_k + inputs.injection_wellhead.temperature) / 2.0

    def keep_trial(self, outlet_k: float) -> None:
        """Hold the trial's outlet temperature until the commit."""
        self.pending_k = outlet_k

    def commit(self) -> None:
        """Make the last trial's outlet temperature the tank's."""
        if self.pending_k is None:
            raise RuntimeError("There is no trial to commit.")
        self.committed_k = self.pending_k
        self.pending_k = None

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Report one statistic of the pending trial."""
        return LoopTrialDiagnostics(
            statistics={"tank_temperature": ModelStatistic(value=self.committed_k, unit="K")},
        )


class ForgetfulLoop(TankLoop):
    """A loop whose trials do not restart from the committed state: each trial is committed at once."""

    def keep_trial(self, outlet_k: float) -> None:
        """Commit the trial straight away."""
        self.committed_k = outlet_k
        self.pending_k = outlet_k


class FirstTrialLoop(TankLoop):
    """A loop whose commit keeps the first trial since the last commit instead of the last one."""

    def keep_trial(self, outlet_k: float) -> None:
        """Hold only the first trial since the last commit."""
        if self.pending_k is None:
            self.pending_k = outlet_k


class SharedTankLoop(TankLoop):
    """A loop whose models share one committed state, as one sharing a cache between instances might."""

    shared_k: ClassVar[float] = INITIAL_TEMPERATURE_K

    def __init__(self, template_dir: Path) -> None:
        """Start from the state every model shares."""
        super().__init__(template_dir)
        self.committed_k = SharedTankLoop.shared_k

    def commit(self) -> None:
        """Commit for every model at once."""
        super().commit()
        SharedTankLoop.shared_k = self.committed_k


def module_of(model: type[TankLoop]) -> SubsurfaceLoopModule:
    """Return the entry a package of ``model`` would register."""
    return SubsurfaceLoopModule(name=model.__name__, create=model)


def test_a_loop_that_keeps_the_contract_passes(tmp_path: Path) -> None:
    """The tank restarts each trial from its committed state and commits the last trial."""
    check_subsurface_loop_module(module_of(TankLoop), tmp_path, CASE)


def test_a_loop_whose_trials_leave_a_trace_fails(tmp_path: Path) -> None:
    """A trial in between must not change the next one's result."""
    with pytest.raises(ConformanceError, match="committed state"):
        check_subsurface_loop_module(module_of(ForgetfulLoop), tmp_path, CASE)


def test_a_loop_that_commits_the_first_trial_fails(tmp_path: Path) -> None:
    """A commit keeps the last trial, not the first."""
    with pytest.raises(ConformanceError, match="last trial"):
        check_subsurface_loop_module(module_of(FirstTrialLoop), tmp_path, CASE)


def test_a_loop_whose_models_share_their_state_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each session's model starts afresh, whatever another model committed."""
    monkeypatch.setattr(SharedTankLoop, "shared_k", INITIAL_TEMPERATURE_K)

    with pytest.raises(ConformanceError):
        check_subsurface_loop_module(module_of(SharedTankLoop), tmp_path, CASE)


def test_a_case_needs_two_different_trials() -> None:
    """The trial in between must differ, or it could not leave a trace."""
    with pytest.raises(ValueError, match="differ"):
        LoopCase(setup=CASE.setup, inputs=CASE.inputs, other_inputs=CASE.inputs, step_s=ONE_YEAR_S)


@pytest.mark.parametrize("step_s", [0.0, -1.0, float("inf"), float("nan")])
def test_a_case_needs_a_positive_finite_step(step_s: float) -> None:
    """A step has a length."""
    with pytest.raises(ValueError, match="step"):
        LoopCase(setup=CASE.setup, inputs=CASE.inputs, other_inputs=CASE.other_inputs, step_s=step_s)
