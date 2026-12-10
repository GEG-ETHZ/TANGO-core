# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A minimal external-model wrapper around ``StandInBackend``, for tests of the base class.

It shows the least a wrapper writes: its own ``prepare`` and ``solve``, the
five hooks, and a ``*State``/``*History`` pair that holds the two work
counters the base class writes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from pydantic import Field, PrivateAttr
from stand_in_loop import StandInBackend

from tango_core.core.errors import ConfigError
from tango_core.core.locked_state import LockedState
from tango_core.core.specs import Common
from tango_core.core.state_methods import StateMethods
from tango_core.external.loop_checks import loop_mass_rate_mismatches, loop_settings_mismatches
from tango_core.external.model_wrapper import ExternalModelWrapper
from tango_module_sdk.contract.envelope import TrialMode
from tango_module_sdk.contract.subsurface_loop import (
    LoopGeometry,
    LoopSettings,
    LoopTrialInputs,
    LoopTrialResult,
)

MASS_RATE_REL_TOL = 1e-9
"""Relative tolerance for the stand-in's mass rates: it conserves mass exactly, so only float noise."""


def stale_nan() -> LockedState[float]:
    """Return a stale ``LockedState`` holding NaN, the start value of every stand-in state field."""
    locked: LockedState[float] = LockedState(float("nan"))
    locked.mark_stale()
    return locked


@dataclass(frozen=True)
class StandInState(StateMethods):
    """The stand-in wrapper's values for one step."""

    trial_solves: LockedState[float] = field(default_factory=stale_nan)
    """Trials since the last accept, written by the base class."""
    solve_seconds: LockedState[float] = field(default_factory=stale_nan)
    """Wall time (s) of those trials' backend calls, written by the base class."""
    production_temperature: LockedState[float] = field(default_factory=stale_nan)
    """Temperature (K) at the production wellhead in the last trial."""


@dataclass
class StandInHistory:
    """Per-step history of ``StandInState``."""

    trial_solves: list[float] = field(default_factory=list)
    solve_seconds: list[float] = field(default_factory=list)
    production_temperature: list[float] = field(default_factory=list)

    def record(self, state: StandInState) -> None:
        """Append ``state`` as one step."""
        self.trial_solves.append(state.trial_solves.get_fresh())
        self.solve_seconds.append(state.solve_seconds.get_fresh())
        self.production_temperature.append(state.production_temperature.get_fresh())


class StandInWrapper(ExternalModelWrapper[LoopGeometry, LoopSettings, LoopTrialInputs, LoopTrialResult]):
    """Wraps ``StandInBackend``; its signatures are already in the loop's messages."""

    trial_mode: ClassVar[TrialMode] = TrialMode.REPEATABLE

    state: StandInState = Field(default_factory=StandInState)
    history: StandInHistory = Field(default_factory=StandInHistory)

    @property
    def model_name(self) -> str:
        """The stand-in loop's name in messages."""
        return "stand-in loop"

    # The backend the tests hand in (see ``around``).
    _stand_in: StandInBackend | None = PrivateAttr(default=None)

    @classmethod
    def around(cls, backend: StandInBackend) -> StandInWrapper:
        """Return a wrapper that reaches ``backend``."""
        wrapper = cls()
        wrapper._stand_in = backend
        return wrapper

    def prepare(self, common: Common, geometry: LoopGeometry) -> None:
        """Check the stand-in's settings against ``common`` and ``geometry``."""
        self._open(common, geometry)

    def solve(self, inputs: LoopTrialInputs, dt_seconds: float) -> LoopTrialResult:
        """Run one trial over the next ``dt_seconds``."""
        return self._trial(inputs, dt_seconds)

    def _backend(self) -> StandInBackend:
        """Return the backend handed in by ``around``."""
        if self._stand_in is None:
            raise RuntimeError("StandInWrapper has no backend; build it with StandInWrapper.around().")
        return self._stand_in

    def _check_settings(self, common: Common, geometry: LoopGeometry, settings: LoopSettings) -> None:
        """Raise ``ConfigError`` if the stand-in's settings disagree with TANGO's."""
        mismatches = loop_settings_mismatches(common, geometry, settings)
        if mismatches:
            raise ConfigError(f"The stand-in loop disagrees with the tango config: {'; '.join(mismatches)}.")

    def _check_result(
        self,
        t_start: float,
        t_end: float,
        inputs: LoopTrialInputs,
        result: LoopTrialResult,
    ) -> None:
        """Raise ``ConfigError`` if the loop lost or gained mass between ``t_start`` and ``t_end`` (s)."""
        mismatches = loop_mass_rate_mismatches(inputs, result, MASS_RATE_REL_TOL)
        if mismatches:
            found = "; ".join(f"{m.mass_rate!r} kg/s at the {m.wellhead} wellhead" for m in mismatches)
            raise ConfigError(
                f"Between t = {t_start:.6g} s and {t_end:.6g} s, the stand-in loop does not conserve mass: "
                f"{found}, {inputs.injection_wellhead.mass_rate!r} kg/s sent.",
            )

    def _record_trial(self, result: LoopTrialResult) -> None:
        """Record the trial's production temperature."""
        self.state.production_temperature.update(result.production_wellhead.temperature)

    def _record_accepted_trial(self) -> None:
        """Record nothing beyond the work counters: the stand-in reports no diagnostics."""
        return
