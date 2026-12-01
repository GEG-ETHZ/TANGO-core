# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``ExternalModelWrapper``: the lifecycle every wrapper of an external model shares, and ``ModelBackend``.

Three levels meet here (OpenSpec change ``add-external-model-wrapper-base``):

- A **component** (a registered type and variant) holds a wrapper and calls
  its ``prepare``, ``solve`` and ``accept``, in TANGO's terms.
- A **wrapper** (a subclass of ``ExternalModelWrapper``, one per model)
  converts between TANGO's terms and the messages its model exchanges,
  checks those values, and records them as ``LockedState``.
- A **backend** (anything that implements ``ModelBackend``) reaches one
  implementation of the model: the package in process today, a separate
  process later. Every backend has the same four operations, so a REST API
  for models in other languages is these operations on the wire.

The base class runs the lifecycle, so every wrapper follows the same rules:

1. ``_open`` (from the wrapper's ``prepare``, when the workflow is built)
   asks the backend to describe the model and the wrapper to check the
   result. Nothing is started.
2. ``set_output_dir`` is allowed only before the first trial.
3. The first trial starts the model, in a temporary run directory that is
   removed when the process exits.
4. ``_trial`` (from the wrapper's ``solve``) runs one trial from the accepted
   time over the next ``dt_seconds``; the caller never passes a start time.
5. A trial that fails, in the backend or in the wrapper's check or record
   of its result, leaves no trial pending.
6. ``accept`` commits the last successful trial, advances the accepted time
   and writes the work counters on the wrapper's state.

What crosses to the model, how it is checked, and what is recorded is each
wrapper's own, through five hooks.
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
import time
from abc import ABC, abstractmethod
from enum import StrEnum
from pathlib import Path
from typing import ClassVar, Generic, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ConfigDict, PrivateAttr

from tango_core.core.locked_state import LockedState
from tango_core.core.specs import Common
from tango_core.core.state_methods import StateMethods

SetupT = TypeVar("SetupT")
"""What TANGO tells the model when the workflow is built (RAFT: the loop's geometry)."""
SettingsT = TypeVar("SettingsT")
"""What the model reports about its own setup."""
InputsT = TypeVar("InputsT")
"""What one trial receives."""
ResultT = TypeVar("ResultT")
"""What one trial returns."""

SetupContraT = TypeVar("SetupContraT", contravariant=True)
SettingsCoT = TypeVar("SettingsCoT", covariant=True)
InputsContraT = TypeVar("InputsContraT", contravariant=True)
ResultCoT = TypeVar("ResultCoT", covariant=True)


class TrialMode(StrEnum):
    """How a model's trials relate to its accepted state."""

    REPEATABLE = "repeatable"
    """Each trial restarts from the accepted state; ``accept`` commits it."""


class ModelBackend(Protocol[SetupContraT, SettingsCoT, InputsContraT, ResultCoT]):
    """One way of reaching an external model: in process today, over HTTP later."""

    def describe(self, setup: SetupContraT) -> SettingsCoT:
        """Report the model's effective settings for ``setup``, writing only values TANGO owns; starts nothing."""
        ...

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Start the model in ``run_dir``; keep its own output files in ``output_dir`` if one is given."""
        ...

    def trial(self, t_start: float, t_end: float, inputs: InputsContraT) -> ResultCoT:
        """Run one trial from the committed state at ``t_start`` (s) to ``t_end`` (s).

        A failure raises a ``TangoError`` and leaves the committed state as it was.
        """
        ...

    def commit(self) -> None:
        """Commit the last successful trial."""
        ...


@runtime_checkable
class WorkCounters(Protocol):
    """The two fields the base class writes on a wrapper's state in ``accept``."""

    @property
    def trial_solves(self) -> LockedState[float]:
        """Trials since the previous accept."""
        ...

    @property
    def solve_seconds(self) -> LockedState[float]:
        """Wall time (s) of those trials' backend calls."""
        ...


class ExternalModelWrapper(BaseModel, StateMethods, ABC, Generic[SetupT, SettingsT, InputsT, ResultT]):
    """The lifecycle every external-model wrapper shares. See the module docstring.

    A subclass declares ``trial_mode``, ``model_name`` and a ``state`` field
    whose class has the two ``WorkCounters`` fields, writes its own
    ``prepare`` and ``solve`` in TANGO's terms on top of ``_open`` and
    ``_trial``, and implements the five hooks.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    trial_mode: ClassVar[TrialMode]
    """How this model's trials relate to its accepted state."""
    model_name: ClassVar[str]
    """The model's name in error messages, for example ``"RAFT"``."""

    # The shared site parameters, from _open; None until prepare has run.
    _common: Common | None = PrivateAttr(default=None)
    # Temporary directory the model runs in; created on the first trial.
    _run_dir: Path | None = PrivateAttr(default=None)
    # Where the model keeps its own output files (set_output_dir); None: nowhere.
    _output_dir: Path | None = PrivateAttr(default=None)
    # Whether the backend has started the model.
    _started: bool = PrivateAttr(default=False)
    # Time (s) of the model's accepted state.
    _accepted_time_seconds: float = PrivateAttr(default=0.0)
    # End time (s) of the last successful trial, until it is accepted or replaced; None: no trial pending.
    _pending_trial_end_seconds: float | None = PrivateAttr(default=None)
    # Successful trials since the previous accept, and the wall time (s) of their backend calls.
    _trial_solves: int = PrivateAttr(default=0)
    _solve_seconds: float = PrivateAttr(default=0.0)

    # ------------------------------------------------------------------
    # Lifecycle, used by the components
    # ------------------------------------------------------------------

    def set_output_dir(self, directory: Path) -> None:
        """Keep the model's own output files in ``directory``.

        Raises:
            RuntimeError: The model has already started.
        """
        if self._started:
            raise RuntimeError(
                f"{type(self).__name__}.set_output_dir() must be called before {self.model_name} starts.",
            )
        self._output_dir = Path(directory).resolve()

    def accept(self) -> None:
        """Commit the last successful trial, advance the accepted time by its length, and write the work counters.

        Raises:
            RuntimeError: No trial is pending.
        """
        if self._pending_trial_end_seconds is None:
            raise RuntimeError(
                f"{type(self).__name__}.accept() called with no {self.model_name} trial to accept.",
            )
        self._record_accepted_trial()
        self._backend().commit()
        self._accepted_time_seconds = self._pending_trial_end_seconds
        self._pending_trial_end_seconds = None
        counters = self._work_counters()
        counters.trial_solves.update(float(self._trial_solves))
        counters.solve_seconds.update(self._solve_seconds)
        self._trial_solves = 0
        self._solve_seconds = 0.0

    # ------------------------------------------------------------------
    # Lifecycle, used by each wrapper's own prepare() and solve()
    # ------------------------------------------------------------------

    def _open(self, common: Common, setup: SetupT) -> SettingsT:
        """Have the backend describe the model for ``setup``, and check its settings; starts nothing.

        Raises:
            ConfigError: The model's settings disagree with TANGO's (from ``_check_settings``).
            TypeError: The wrapper's state lacks the work counters.
        """
        self._work_counters()
        settings = self._backend().describe(setup)
        self._check_settings(common, setup, settings)
        self._common = common
        return settings

    def _trial(self, inputs: InputsT, dt_seconds: float) -> ResultT:
        """Run one trial over the next ``dt_seconds`` from the accepted state, check and record it, and keep it pending.

        Raises:
            RuntimeError: ``prepare`` has not run.
            TangoError: The backend, or the wrapper's check or record of the result, failed; no trial is
                then pending.
        """
        if self._common is None:
            raise RuntimeError(f"{type(self).__name__}: prepare() must run before the first trial.")
        if not self._started:
            self._start()
        t_start = self._accepted_time_seconds
        t_end = t_start + dt_seconds
        self._pending_trial_end_seconds = None
        started = time.perf_counter()
        result = self._backend().trial(t_start, t_end, inputs)
        self._solve_seconds += time.perf_counter() - started
        self._trial_solves += 1
        self._check_result(t_start, t_end, inputs, result)
        self._record_trial(result)
        self._pending_trial_end_seconds = t_end
        return result

    def _shared_common(self) -> Common:
        """Return the shared site parameters ``prepare`` received, for the wrapper's conversions.

        Raises:
            RuntimeError: ``prepare`` has not run.
        """
        if self._common is None:
            raise RuntimeError(f"{type(self).__name__}: prepare() has not run.")
        return self._common

    # ------------------------------------------------------------------
    # Hooks, written by each model's wrapper
    # ------------------------------------------------------------------

    @abstractmethod
    def _backend(self) -> ModelBackend[SetupT, SettingsT, InputsT, ResultT]:
        """Return the backend that reaches this wrapper's model."""
        raise NotImplementedError

    @abstractmethod
    def _check_settings(self, common: Common, setup: SetupT, settings: SettingsT) -> None:
        """Raise ``ConfigError`` if the model's settings disagree with TANGO's ``common`` and ``setup``."""
        raise NotImplementedError

    @abstractmethod
    def _check_result(self, t_start: float, t_end: float, inputs: InputsT, result: ResultT) -> None:
        """Raise a ``TangoError`` if a trial's result breaks what TANGO relies on; the error names the time window."""
        raise NotImplementedError

    @abstractmethod
    def _record_trial(self, result: ResultT) -> None:
        """Record a checked trial's result, and anything else the model reports about it.

        Runs before the trial counts as pending, so a failure here leaves no trial pending.
        """
        raise NotImplementedError

    @abstractmethod
    def _record_accepted_trial(self) -> None:
        """Record what the model reports about the trial about to be committed; called by ``accept`` before the commit."""
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _start(self) -> None:
        """Create the run directory, register its removal at exit, and have the backend start the model in it."""
        run_dir = Path(tempfile.mkdtemp(prefix=f"tango_{self.model_name.lower()}_"))
        atexit.register(shutil.rmtree, run_dir, ignore_errors=True)
        self._backend().start(run_dir, self._output_dir)
        self._run_dir = run_dir
        self._started = True

    def _work_counters(self) -> WorkCounters:
        """Return the wrapper's state as the two work counters.

        Raises:
            TypeError: The wrapper has no ``state`` with ``trial_solves`` and ``solve_seconds``.
        """
        state = getattr(self, "state", None)
        if not isinstance(state, WorkCounters):
            raise TypeError(
                f"{type(self).__name__}.state needs the fields trial_solves and solve_seconds "
                "(see tango_core.external.model_wrapper.WorkCounters).",
            )
        return state
