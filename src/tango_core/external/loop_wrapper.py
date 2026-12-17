# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``ExternalLoopWrapper``: TANGO's side of a subsurface-loop model, whatever the model.

A loop model solves the wells and the rock around them through the
subsurface-loop contract (``tango_module_sdk.contract.subsurface_loop``).
TANGO sends the injection wellhead's mass rate and temperature and the
production wellhead's pressure, and the model returns the injection
pressure, the production temperature and the mass rate at both wellheads
(see ``tango_core.components.well.grouped_subsurface``'s "Boundary
conditions"). Everything on TANGO's side that does not depend on the model
is here:

- Conversion. TANGO's streams carry enthalpy and the contract carries
  temperature; the wrapper converts with TANGO's own fluid properties
  (``FluidState``, ``common.fluid_name``/``coolprop_backend``), not with the
  model's equation of state. The inlet temperature is converted at the inlet
  stream's pressure, the injection pressure of the previous pass;
  ``SystemBCIteration`` iterates until that pressure stops changing.
- TANGO's checks of what crosses (``tango_core.external.loop_checks``): the
  model's settings against TANGO's config (site, segment lengths, wellhead
  conditions), and in each trial the mass rate at both wellheads against the
  loop's. Mass flow is constant around a sealed loop, up to the model's
  solver tolerance, which the model reports (``LoopSettings.mass_rate_rel_tol``); and for a model
  that represents liquid only (``LoopSettings.liquid_only``), that its outlet is liquid.
- Records. ``state``/``history`` hold, per timestep, the values at both
  wellheads, how much work the timestep took (trial solves, wall time), the
  model's own statistics of the accepted trial (``ModelStatisticsHistory``),
  and the accepted trial's profile along the well when the model reports one.
  The profile is recorded, not checked: it is the model's interior.

Nothing here names a model. The loop component connects the wrapper to its
module (``connect``): the module's registered name, and the backend that
reaches it, in process or over REST (``tango_core.external.loop_connection``).
What a model needs checked beyond the loop's checks, it reports in its settings.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar, Protocol

from pydantic import Field, PrivateAttr

from tango_core.core.errors import ConfigError, SaturationError
from tango_core.core.fluid_state import FluidState
from tango_core.core.locked_state import LockedState
from tango_core.core.specs import Common
from tango_core.core.state_methods import StateMethods
from tango_core.core.stream import Stream
from tango_core.external.loop_checks import (
    loop_mass_rate_mismatches,
    loop_settings_mismatches,
    not_liquid_reason,
)
from tango_core.external.model_wrapper import ExternalModelWrapper, ModelBackend
from tango_module_sdk.contract.envelope import TrialMode
from tango_module_sdk.contract.subsurface_loop import (
    InjectionWellheadInputs,
    LoopSettings,
    LoopSetup,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialResult,
    LoopWellProfile,
    ModelStatistic,
    ProductionWellheadInputs,
)


@dataclass
class ModelStatisticsHistory:
    """A loop model's own statistics: one list per name, with one value per recorded timestep."""

    values: dict[str, list[float]] = field(default_factory=dict)
    """Each statistic's value at each recorded timestep; NaN where the model did not report it."""
    units: dict[str, str] = field(default_factory=dict)
    """Each statistic's unit, as the model reported it."""
    timesteps: int = 0
    """How many timesteps have been recorded."""

    def record(self, statistics: Mapping[str, ModelStatistic]) -> None:
        """Append one timestep: each reported value under its name, NaN for a name not reported."""
        for name, statistic in statistics.items():
            self.values.setdefault(name, [math.nan] * self.timesteps).append(statistic.value)
            self.units[name] = statistic.unit
        self.timesteps += 1
        for column in self.values.values():
            if len(column) < self.timesteps:
                column.append(math.nan)


def stale_nan() -> LockedState[float]:
    """Return a stale ``LockedState`` holding NaN."""
    locked: LockedState[float] = LockedState(math.nan)
    locked.mark_stale()
    return locked


def stale_list() -> LockedState[list[float]]:
    """Return a stale ``LockedState`` holding an empty list."""
    locked: LockedState[list[float]] = LockedState([])
    locked.mark_stale()
    return locked


def stale_statistics() -> LockedState[dict[str, ModelStatistic]]:
    """Return a stale ``LockedState`` holding no statistics."""
    locked: LockedState[dict[str, ModelStatistic]] = LockedState({})
    locked.mark_stale()
    return locked


@dataclass(frozen=True)
class ExternalLoopState(StateMethods):
    """A loop model's values for one TANGO timestep, as the model reports them."""

    P_inlet: LockedState[float] = field(default_factory=stale_nan)
    """Pressure (Pa) at the well inlet (injection wellhead), solved by the model."""
    T_inlet: LockedState[float] = field(default_factory=stale_nan)
    """Temperature (K) at the well inlet (set by tango)."""
    mass_rate_inlet: LockedState[float] = field(default_factory=stale_nan)
    """Mass flow (kg/s) into the well inlet (set by tango: the loop's mass rate)."""
    P_outlet: LockedState[float] = field(default_factory=stale_nan)
    """Pressure (Pa) at the well outlet (production wellhead; set by tango:
    ``target_extraction_pressure``)."""
    T_outlet: LockedState[float] = field(default_factory=stale_nan)
    """Temperature (K) at the well outlet, solved by the model."""
    mass_rate_outlet: LockedState[float] = field(default_factory=stale_nan)
    """Mass flow (kg/s) out of the well outlet, solved by the model."""
    trial_solves: LockedState[float] = field(default_factory=stale_nan)
    """Model solves this timestep took, one per tango injection-enthalpy iteration."""
    solve_seconds: LockedState[float] = field(default_factory=stale_nan)
    """Wall time (s) of all of this timestep's model trials, including the backend's checks."""
    statistics: LockedState[dict[str, ModelStatistic]] = field(default_factory=stale_statistics)
    """The model's own statistics of the accepted trial, under the model's names and units."""
    s_nodes: LockedState[list[float]] = field(default_factory=stale_list)
    """Distance (m) along the well of each node, from the inlet (injection wellhead) to the outlet
    (production wellhead); empty if the model reports no profile."""
    P_nodes: LockedState[list[float]] = field(default_factory=stale_list)
    """Pressure (Pa) at each node."""
    T_nodes: LockedState[list[float]] = field(default_factory=stale_list)
    """Temperature (K) at each node."""
    h_nodes: LockedState[list[float]] = field(default_factory=stale_list)
    """Specific enthalpy (J/kg) at each node, from (``P_nodes``, ``T_nodes``) with tango's fluid properties,
    not the model's own equation of state."""


@dataclass
class ExternalLoopHistory:
    """Per-timestep history of ``ExternalLoopState``, one list per field."""

    P_inlet: list[float] = field(default_factory=list)
    T_inlet: list[float] = field(default_factory=list)
    mass_rate_inlet: list[float] = field(default_factory=list)
    P_outlet: list[float] = field(default_factory=list)
    T_outlet: list[float] = field(default_factory=list)
    mass_rate_outlet: list[float] = field(default_factory=list)
    trial_solves: list[float] = field(default_factory=list)
    solve_seconds: list[float] = field(default_factory=list)
    statistics: ModelStatisticsHistory = field(default_factory=ModelStatisticsHistory)
    s_nodes: list[list[float]] = field(default_factory=list)
    P_nodes: list[list[float]] = field(default_factory=list)
    T_nodes: list[list[float]] = field(default_factory=list)
    h_nodes: list[list[float]] = field(default_factory=list)

    def record(self, state: ExternalLoopState) -> None:
        """Append ``state`` as one timestep entry."""
        self.P_inlet.append(state.P_inlet.get_fresh())
        self.T_inlet.append(state.T_inlet.get_fresh())
        self.mass_rate_inlet.append(state.mass_rate_inlet.get_fresh())
        self.P_outlet.append(state.P_outlet.get_fresh())
        self.T_outlet.append(state.T_outlet.get_fresh())
        self.mass_rate_outlet.append(state.mass_rate_outlet.get_fresh())
        self.trial_solves.append(state.trial_solves.get_fresh())
        self.solve_seconds.append(state.solve_seconds.get_fresh())
        self.statistics.record(state.statistics.get_fresh())
        self.s_nodes.append(list(state.s_nodes.get_fresh()))
        self.P_nodes.append(list(state.P_nodes.get_fresh()))
        self.T_nodes.append(list(state.T_nodes.get_fresh()))
        self.h_nodes.append(list(state.h_nodes.get_fresh()))


RESERVED_STATISTIC_NAMES = frozenset(f.name for f in dataclasses.fields(ExternalLoopHistory))
"""Names a model's statistic may not take: TANGO's own records of the loop, whose summary columns
a statistic of the same name would take."""


@dataclass(frozen=True)
class ExternalLoopResult:
    """What one trial of a loop model gives the loop component, in tango's terms."""

    T_inlet: float
    """Inlet temperature (K) sent to the model."""
    P_inlet: float
    """Inlet (injection wellhead) pressure (Pa) the model solved for."""
    P_outlet: float
    """Outlet pressure (Pa)."""
    T_outlet: float
    """Outlet temperature (K)."""
    h_outlet: float
    """Outlet specific enthalpy (J/kg), from (``P_outlet``, ``T_outlet``) with tango's fluid properties."""


class LoopModelBackend(ModelBackend[LoopSetup, LoopSettings, LoopTrialInputs, LoopTrialResult], Protocol):
    """What ``ExternalLoopWrapper`` needs from a backend: the loop's four operations, and the diagnostics."""

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Return the model's profile along the well and its own statistics of the last successful trial."""
        ...


class ExternalLoopWrapper(ExternalModelWrapper[LoopSetup, LoopSettings, LoopTrialInputs, LoopTrialResult]):
    """TANGO's side of a subsurface-loop model. See the module docstring."""

    trial_mode: ClassVar[TrialMode] = TrialMode.REPEATABLE

    state: ExternalLoopState = Field(default_factory=ExternalLoopState)
    history: ExternalLoopHistory = Field(default_factory=ExternalLoopHistory)

    # The name the module is registered under, and the backend that reaches it; from connect().
    _module_name: str | None = PrivateAttr(default=None)
    _loop_backend: LoopModelBackend | None = PrivateAttr(default=None)
    # The URL of the module's server; None while it runs in this process.
    _remote_url: str | None = PrivateAttr(default=None)
    # What the model reported about its setup, from prepare(); it says how to check each trial.
    _settings: LoopSettings | None = PrivateAttr(default=None)
    # The profile along the well of the last successful trial, recorded when it is accepted.
    _pending_profile: LoopWellProfile | None = PrivateAttr(default=None)

    # ------------------------------------------------------------------
    # Called by the loop component
    # ------------------------------------------------------------------

    def connect(self, module_name: str, backend: LoopModelBackend, remote_url: str | None = None) -> None:
        """Reach the module registered as ``module_name`` through ``backend``, before ``prepare``.

        Args:
            module_name: The name the module's package registers; it names the model in messages
                and its records in TANGO's outputs.
            backend: The in-process adapter or the REST client that reaches the module.
            remote_url: The URL of the module's server; ``None`` when it runs in this process.
        """
        self._module_name = module_name
        self._loop_backend = backend
        self._remote_url = remote_url

    @property
    def model_name(self) -> str:
        """The module's registered name (``"loop model"`` before ``connect``)."""
        return self._module_name or "loop model"

    @property
    def output_name(self) -> str:
        """The module's registered name, which names the model's records in TANGO's outputs.

        Its columns are ``<component>.<output_name>_<value>``, and its own output files go to a
        folder of that name.
        """
        return self.model_name

    def prepare(self, common: Common, setup: LoopSetup) -> None:
        """Have the model describe itself for ``setup`` (its template and the loop's geometry), and check its settings against TANGO's.

        Raises:
            ConfigError: The model's settings disagree with the tango config.
        """
        self._settings = self._open(common, setup)

    def solve(self, inlet: Stream, dt_seconds: float, P_outlet: float) -> ExternalLoopResult:
        """Run one trial over the next ``dt_seconds`` from the model's accepted state; fill ``state``.

        The model gets the inlet's mass rate and temperature and the outlet
        pressure ``P_outlet`` (Pa), and solves for the inlet pressure.
        ``inlet.P`` only sets the pressure at which the inlet enthalpy is
        converted to temperature.

        Raises:
            TangoError: The model failed, or its result broke TANGO's checks.
        """
        common = self._shared_common()
        fluid, backend = common.fluid_name, common.coolprop_backend
        T_inlet = FluidState.with_HP(fluid, inlet.h.get_fresh(), inlet.P.get_fresh(), backend).T
        inputs = LoopTrialInputs(
            injection_wellhead=InjectionWellheadInputs(
                mass_rate=inlet.mass_rate.get_fresh(),
                temperature=T_inlet,
            ),
            production_wellhead=ProductionWellheadInputs(pressure=P_outlet),
        )
        result = self._trial(inputs, dt_seconds)
        production = result.production_wellhead
        outlet_state = FluidState.with_PT(fluid, production.pressure, production.temperature, backend)
        return ExternalLoopResult(
            T_inlet=T_inlet,
            P_inlet=result.injection_wellhead.pressure,
            P_outlet=production.pressure,
            T_outlet=production.temperature,
            h_outlet=outlet_state.H,
        )

    def remote_url(self) -> str | None:
        """Return the URL of the server the model runs on, or ``None`` when it runs in this process."""
        return self._remote_url

    # ------------------------------------------------------------------
    # Hooks of the base class
    # ------------------------------------------------------------------

    def _backend(self) -> LoopModelBackend:
        """Return the backend that reaches the model.

        Raises:
            RuntimeError: ``connect`` has not run.
        """
        if self._loop_backend is None:
            raise RuntimeError(f"{type(self).__name__}: connect() must run before prepare().")
        return self._loop_backend

    def _check_settings(self, common: Common, setup: LoopSetup, settings: LoopSettings) -> None:
        """Raise ``ConfigError`` if the model's settings disagree with the tango config.

        The site (fluid, rock, initial temperature), the segment lengths and
        the conditions each wellhead fixes must all agree.
        """
        mismatches = loop_settings_mismatches(common, setup.geometry, settings)
        if mismatches:
            raise ConfigError(
                f"{self.model_name}'s settings disagree with the tango config: {'; '.join(mismatches)}. "
                "Both describe the same loop; make them agree.",
            )

    def _check_result(
        self,
        t_start: float,
        t_end: float,
        inputs: LoopTrialInputs,
        result: LoopTrialResult,
    ) -> None:
        """Raise unless both wellheads carry the loop's mass rate, and the outlet is liquid if it has to be.

        Both limits are the model's own (``LoopSettings``): how closely it conserves mass
        (``mass_rate_rel_tol``), and whether it represents liquid only (``liquid_only``).

        Raises:
            ConfigError: A wellhead's mass rate strays from the loop's by more than ``mass_rate_rel_tol``.
            SaturationError: The model represents liquid only, and its outlet is not a compressed liquid.
        """
        settings = self._prepared_settings()
        mismatches = loop_mass_rate_mismatches(inputs, result, settings.mass_rate_rel_tol)
        if mismatches:
            found = "; ".join(f"{m.mass_rate!r} kg/s at the {m.wellhead} wellhead" for m in mismatches)
            raise ConfigError(
                f"Between t = {t_start:.6g} s and {t_end:.6g} s, {self.model_name} returned {found}, but the "
                f"loop's mass rate is {inputs.injection_wellhead.mass_rate!r} kg/s. Mass flow is constant "
                f"along a sealed loop, up to {self.model_name}'s solver tolerance "
                f"(relative {settings.mass_rate_rel_tol:g}).",
            )
        if settings.liquid_only:
            common = self._shared_common()
            production = result.production_wellhead
            P, T = production.pressure, production.temperature
            reason = not_liquid_reason(common.fluid_name, P, T, common.coolprop_backend)
            if reason is not None:
                raise SaturationError(
                    f"{self.model_name}'s well outlet at {P:.6g} Pa and {T:.6g} K is {reason}; "
                    f"{self.model_name} represents compressed liquid only.",
                )

    def _prepared_settings(self) -> LoopSettings:
        """Return what the model reported in ``prepare``.

        Raises:
            RuntimeError: ``prepare`` has not run.
        """
        if self._settings is None:
            raise RuntimeError(f"{type(self).__name__}: prepare() must run before the first trial.")
        return self._settings

    def _record_trial(self, result: LoopTrialResult) -> None:
        """Write the values at both wellheads, and the model's statistics of this trial, into ``state``.

        The diagnostics are read and checked first, so a trial whose diagnostics
        cannot be read or recorded changes no state. The trial's profile along
        the well is kept, and recorded if the trial is accepted.

        Raises:
            ConfigError: A statistic takes the name of one of TANGO's own records.
        """
        diagnostics = self._backend().diagnostics()
        clashes = sorted(RESERVED_STATISTIC_NAMES.intersection(diagnostics.statistics))
        if clashes:
            raise ConfigError(
                f"{self.model_name} reports statistics named {clashes}, which TANGO already records "
                "for every loop model; the model has to name them differently.",
            )
        injection, production = result.injection_wellhead, result.production_wellhead
        s = self.state
        s.P_inlet.update(injection.pressure)
        s.T_inlet.update(injection.temperature)
        s.mass_rate_inlet.update(injection.mass_rate)
        s.P_outlet.update(production.pressure)
        s.T_outlet.update(production.temperature)
        s.mass_rate_outlet.update(production.mass_rate)
        s.statistics.update(dict(diagnostics.statistics))
        self._pending_profile = diagnostics.well_profile

    def _record_accepted_trial(self) -> None:
        """Write the pending trial's profile along the well into ``state``, before the model commits it.

        Without a profile, the node lists are empty.
        """
        profile = self._pending_profile
        s = self.state
        if profile is None:
            for nodes in (s.s_nodes, s.P_nodes, s.T_nodes, s.h_nodes):
                nodes.update([])
            return
        common = self._shared_common()
        fluid, backend = common.fluid_name, common.coolprop_backend
        s.s_nodes.update(list(profile.distance))
        s.P_nodes.update(list(profile.pressure))
        s.T_nodes.update(list(profile.temperature))
        s.h_nodes.update(
            [
                FluidState.with_PT(fluid, P, T, backend).H
                for P, T in zip(profile.pressure, profile.temperature, strict=True)
            ],
        )
