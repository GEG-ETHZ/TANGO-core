# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""``SurrogateWrapper``: runs a trained surrogate of RAFT's closed-loop AGS model in RAFT's place.

The surrogate (GEG-ETHZ/raft-ags-surrogate, the optional ``surrogate`` dependency
group) is a pair of small networks trained on RAFT runs of the loop. Given the
loop's static parameters and, per timestep, the injection mass rate and
temperature and the production wellhead pressure, it predicts the injection
wellhead pressure and the production wellhead temperature. It replaces
``RaftWrapper`` exactly where RAFT sits: the same boundary conditions (see
``tango_core.components.well.grouped_subsurface``, "Boundary conditions"), the
same lifecycle (``solve()`` runs a *trial* from the last accepted state as
often as tango's injection-enthalpy iteration needs, ``accept()`` keeps the
last trial) and the same per-timestep ``state`` and ``history``
(``RaftWrapperState``/``RaftWrapperHistory``, so the recorded history has the
same fields by construction).

The surrogate was trained with RAFT's coupling API, so it reproduces RAFT with
tango's RAFT template: Boussinesq water (``density: 1000``) and
temperature-dependent viscosity (``viscosity: -1``). tango converts between
enthalpy and temperature with its own fluid properties, as ``RaftWrapper`` does,
so the 0.6-1.2% difference in the loop's enthalpy gain that ``raft_wrapper``
describes applies unchanged.

**Out of range is an error.** The surrogate is valid only inside the domain it
was trained on (``surrogate.json``, ``domain``). Every input outside it raises,
and the surrogate never extrapolates quietly:

- A static parameter (rock properties, surface temperature, thermal gradient,
  depth, lateral length, well diameter and roughness) or the bottom rock
  temperature they imply: ``ConfigError`` from ``prepare()``.
- The step's length, more than the trained number of steps, or an injection
  temperature not below the rock's: ``ComponentSolveError`` from ``solve()``.
- A control (mass rate, injection temperature, production pressure) outside its
  trained range: ``ComponentSolveError`` from ``accept()``, not ``solve()``.
  tango's injection-enthalpy iteration starts the first timestep from a cold
  guess (the surface temperature, below the surrogate's lowest trained injection
  temperature) and converges from there, so a trial may stray out of range on
  its way to the answer. The runtime evaluates such a trial at the nearest edge
  of the range (``in_range`` is False), which is a guess for the iteration and
  never an extrapolation, and refuses to accept it. A timestep whose converged
  trial has a control out of range therefore fails, and no out-of-range result
  is ever accepted or recorded.

A ``TangoError`` is what an optimizer treats as an infeasible design.

What the surrogate has no counterpart for in RAFT's record: it has one step per
timestep (``accepted_steps`` and ``attempts`` are 1, the step rejections 0,
``dt_accepted`` the timestep). It is a sealed loop, so ``mass_rate_outlet`` is the
inlet's. The well profile (pressure, temperature, Reynolds number and heat
transfer coefficient along the well) is the surrogate's own, from networks, on
the same nodes and elements as RAFT's.

The ``raft_surrogate:`` block of a tango config is this object; ``model`` names the
folder of the exported surrogate.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from types import ModuleType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from tango_core.core.errors import ComponentSolveError, ConfigError
from tango_core.core.fluid_state import FluidState
from tango_core.core.specs import Common
from tango_core.core.state_methods import StateMethods
from tango_core.core.stream import Stream
from tango_core.external.raft_wrapper import (
    RAFT_FLUID_TYPES,
    LoopGeometry,
    RaftLoopResult,
    RaftWrapperHistory,
    RaftWrapperState,
    _check_liquid,
)

_REL_TOL = 1e-9
"""Relative tolerance for the injection and production wells to count as the same length."""


def _runtime() -> ModuleType:
    """Return ``raft_ags_surrogate.runtime``, importing it only when a surrogate run starts.

    Raises:
        ConfigError: The surrogate package is not installed.
    """
    try:
        from raft_ags_surrogate import runtime
    except ImportError as exc:
        raise ConfigError(
            "grouped_subsurface variant 'raft_surrogate' needs the optional raft-ags-surrogate dependency "
            "(Python 3.11 or newer): run `just setup-surrogate` (or `uv sync --group surrogate`).",
        ) from exc
    return runtime


class SurrogateWrapper(BaseModel, StateMethods):
    """The ``raft_surrogate:`` config block, and the surrogate it runs. See the module docstring."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    model: str = Field(frozen=True)
    """Path to the exported surrogate folder (``surrogate.json`` and the weight files), absolute or
    relative to the working directory. It ships in ``templates/surrogate/``."""

    state: RaftWrapperState = Field(default_factory=RaftWrapperState)
    history: RaftWrapperHistory = Field(default_factory=RaftWrapperHistory)

    # The loaded runtime (raft_ags_surrogate.runtime.SurrogateLoop), set by prepare().
    _loop: Any = PrivateAttr(default=None)
    _common: Common | None = PrivateAttr(default=None)
    # Total wellhead-to-wellhead flow path (m): injection + horizontal + production.
    # The last trial's wellhead values (T_inlet, P_inlet, P_outlet, T_outlet); written to state by accept().
    _trial: RaftLoopResult | None = PrivateAttr(default=None)
    # Work done since the last accept(); written into state by accept().
    _trial_solves: int = PrivateAttr(default=0)
    _solve_seconds: float = PrivateAttr(default=0.0)

    def prepare(self, common: Common, geometry: LoopGeometry) -> None:
        """Load the surrogate and set its static parameters from the tango config.

        Raises:
            ConfigError: The surrogate package or folder is missing or unreadable, the fluid is not
                one the surrogate supports, the injection and production wells differ in length, or
                a static parameter (or the bottom rock temperature) is outside the trained domain.
        """
        runtime = _runtime()
        if common.fluid_name not in RAFT_FLUID_TYPES:
            raise ConfigError(
                f"grouped_subsurface variant 'raft_surrogate' supports fluid_name {sorted(RAFT_FLUID_TYPES)}, "
                f"not {common.fluid_name!r}.",
            )
        if not math.isclose(geometry.injection_length, geometry.production_length, rel_tol=_REL_TOL):
            raise ConfigError(
                f"grouped_subsurface variant 'raft_surrogate' models a loop with one depth, but the injection "
                f"well is {geometry.injection_length} m and the production well "
                f"{geometry.production_length} m.",
            )
        folder = Path(self.model)
        if not (folder / "surrogate.json").is_file():
            raise ConfigError(
                f"raft_surrogate.model {self.model!r} is not a surrogate folder: no surrogate.json in it "
                f"(absolute, or relative to the working directory {Path.cwd()}).",
            )
        try:
            loop = runtime.SurrogateLoop.load(folder)
        except (ValueError, KeyError, OSError) as exc:
            raise ConfigError(f"raft_surrogate.model {self.model!r} could not be loaded: {exc}") from exc
        static = {
            "depth": geometry.injection_length,
            "lateral_length": geometry.horizontal_length,
            "thermal_gradient": common.thermal_gradient,
            "surface_temperature": common.surface_temperature,
            "rock_k": common.rock_k,
            "rock_density": common.rock_density,
            "rock_cp": common.rock_cp,
            "diameter": geometry.diameter,
            "pipe_roughness": geometry.pipe_roughness,
        }
        try:
            loop.prepare(static)
        except runtime.OutOfRangeError as exc:
            raise ConfigError(
                f"raft_surrogate.model {self.model!r} cannot model this site: {exc} Use the RAFT variant "
                "for cases outside the surrogate's trained domain.",
            ) from exc
        self._loop = loop
        self._common = common

    def solve(self, inlet: Stream, dt_seconds: float, P_outlet: float) -> RaftLoopResult:
        """Run one surrogate trial over the next ``dt_seconds`` from the accepted state; fill ``state``.

        The surrogate gets the inlet's mass rate and temperature and the outlet pressure
        ``P_outlet`` (Pa), and predicts the inlet pressure and the outlet temperature (see the
        module docstring). ``inlet.P`` only sets the pressure at which the inlet enthalpy is
        converted to temperature.

        A control outside its trained range does not raise here but in ``accept`` (see the module
        docstring); the trial is then a guess at the range's edge.

        Raises:
            ComponentSolveError: The step's length or number, or the injection temperature against
                the rock's, is outside the trained domain.
            SaturationError: The outlet state of an in-range trial is not liquid, which the
                single-phase model the surrogate imitates can't represent.
        """
        assert self._loop is not None and self._common is not None
        runtime = _runtime()
        fluid, backend = self._common.fluid_name, self._common.coolprop_backend
        mass_rate = inlet.mass_rate.get_fresh()
        T_inlet = FluidState.with_HP(fluid, inlet.h.get_fresh(), inlet.P.get_fresh(), backend).T

        started = time.perf_counter()
        try:
            result = self._loop.solve(mass_rate, T_inlet, P_outlet, dt_seconds)
        except runtime.OutOfRangeError as exc:
            raise ComponentSolveError(
                f"raft_surrogate.model {self.model!r} was asked for a case outside its trained domain "
                f"(step {self._loop.steps_accepted}, mass rate {mass_rate:.6g} kg/s, inlet "
                f"T = {T_inlet:.6g} K, outlet P = {P_outlet:.6g} Pa, dt = {dt_seconds:.6g} s): {exc} "
                "Use the RAFT variant for cases outside the surrogate's trained domain.",
            ) from exc
        self._solve_seconds += time.perf_counter() - started
        self._trial_solves += 1

        P_inlet, T_outlet = float(result.P_inlet), float(result.T_outlet)
        if result.in_range:  # a guess at the range's edge is never accepted, so its outlet needs no check
            _check_liquid(fluid, P_outlet, T_outlet, backend)
        outlet_state = FluidState.with_PT(fluid, P_outlet, T_outlet, backend)
        loop_result = RaftLoopResult(
            T_inlet=T_inlet,
            P_inlet=P_inlet,
            P_outlet=P_outlet,
            T_outlet=T_outlet,
            h_outlet=outlet_state.H,
        )
        self._trial = loop_result

        s = self.state
        s.P_inlet.update(P_inlet)
        s.T_inlet.update(T_inlet)
        s.mass_rate_inlet.update(mass_rate)
        s.P_outlet.update(P_outlet)
        s.T_outlet.update(T_outlet)
        s.mass_rate_outlet.update(mass_rate)  # a sealed loop
        s.accepted_steps.update(1.0)
        s.attempts.update(1.0)
        s.cut_extrapolation.update(0.0)
        s.cut_newton.update(0.0)
        s.constraint_switches.update(0.0)
        s.dt_min_proceeds.update(0.0)
        s.dt_accepted.update([dt_seconds])
        return loop_result

    def accept(self) -> None:
        """Keep the last trial as the accepted state, and record this timestep's work and well profile in ``state``.

        Raises:
            ComponentSolveError: A control of the last trial was outside the trained range.
            RuntimeError: There is no trial to accept.
        """
        if self._loop is None or self._trial is None:
            raise RuntimeError("SurrogateWrapper.accept() called with no surrogate trial to accept.")
        assert self._common is not None
        try:
            self._loop.accept()
        except _runtime().OutOfRangeError as exc:
            raise ComponentSolveError(
                f"raft_surrogate.model {self.model!r} was asked for a case outside its trained domain (step "
                f"{self._loop.steps_accepted}): {exc} Use the RAFT variant for cases outside the "
                "surrogate's trained domain.",
            ) from exc
        # After accept(), so an out-of-range trial (whose profile can be unphysical) is never recorded.
        self._record_well_profile()
        self._trial = None
        self.state.trial_solves.update(float(self._trial_solves))
        self.state.solve_seconds.update(self._solve_seconds)
        self._trial_solves = 0
        self._solve_seconds = 0.0

    def _record_well_profile(self) -> None:
        """Write the profile along the well that the surrogate predicts into ``state``.

        Recorded only, not checked: the profile is the surrogate's interior.
        ``h_nodes`` comes from the pressures and temperatures with tango's fluid
        properties, as for RAFT.
        """
        assert self._loop is not None and self._common is not None
        fluid, backend = self._common.fluid_name, self._common.coolprop_backend
        (profile,) = self._loop.well_profiles()
        s_nodes = [float(x) for x in profile.s]
        P_nodes = [float(P) for P in profile.p]
        T_nodes = [float(T) for T in profile.T]
        s = self.state
        s.s_nodes.update(s_nodes)
        s.P_nodes.update(P_nodes)
        s.T_nodes.update(T_nodes)
        s.h_nodes.update(
            [FluidState.with_PT(fluid, P, T, backend).H for P, T in zip(P_nodes, T_nodes, strict=True)],
        )
        s.s_elements.update([float(x) for x in profile.s_mid])
        s.mass_rate_elements.update([float(q) for q in profile.q])
        s.reynolds_elements.update([float(re) for re in profile.reynolds])
        s.heat_transfer_coefficient_elements.update([float(hc) for hc in profile.heat_transfer_coefficient])
