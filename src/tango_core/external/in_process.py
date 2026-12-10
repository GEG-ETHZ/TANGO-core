# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""In-process adapters: TANGO's side of each kind's contract, for a module running in TANGO's own process.

Each adapter offers the operations its kind's REST client offers (``HttpBackend`` for a
subsurface loop, ``HttpSurfacePlantBackend`` for a surface plant), so a wrapper reaches a module
the same way in process and over REST, and the two can be compared on the same run:

- ``InProcessLoopBackend``: ``describe``, ``start``, ``trial``, ``commit``, ``diagnostics``.
- ``InProcessSurfacePlantBackend``: ``describe``, ``evaluate``, ``bounds``, ``close``.

Errors follow what a module's server reports over REST, raised as the client raises them:

- A module's own ``ModelError`` becomes the TANGO error of its kind (``MODEL_ERROR_TYPES``),
  with the module's message as it is, as the REST client raises it. A TANGO error raised by a
  module that uses TANGO (RAFT's backend) passes through unchanged.
- A module answering with the wrong message, or the wrong number of results, raises
  ``ModuleContractError``. Like the REST client's ``ExternalProtocolError`` it is not a
  ``TangoError``, so no optimizer mistakes a broken module for an infeasible design.
- Any other exception propagates unchanged, with its traceback; over REST the server logs it
  and the client raises ``ExternalExecutionError`` instead.

Each call into the module runs at the adapter's ``log_level``, set on the module's package logger
for that call alone (``tango_module_sdk.module_logging``), as the SDK's server does for a session's
calls. TANGO's own log level does not reach the module: unless asked otherwise, a module in
TANGO's process logs at ``DEFAULT_MODULE_LOG_LEVEL``.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

from tango_core.core.errors import ComponentSolveError, ConfigError, ConvergenceError, TangoError
from tango_module_sdk.contract.envelope import ErrorKind, LogLevel, ModelError
from tango_module_sdk.contract.subsurface_loop import (
    LoopGeometry,
    LoopSettings,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialResult,
)
from tango_module_sdk.contract.surface_plant import (
    InputRange,
    OperatingPoints,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
)
from tango_module_sdk.module_logging import logging_at
from tango_module_sdk.modules import (
    SubsurfaceLoopModel,
    SubsurfaceLoopModule,
    SurfacePlantModel,
    SurfacePlantModule,
)
from tango_module_sdk.sessions import RepeatableModel, ReportsDiagnostics, StatelessModel

MessageT = TypeVar("MessageT")

DEFAULT_MODULE_LOG_LEVEL = LogLevel.WARNING
"""How much a module in TANGO's process logs unless TANGO is asked otherwise: only what may be wrong."""

MODEL_ERROR_TYPES: dict[ErrorKind, type[TangoError]] = {
    ErrorKind.CONFIGURATION: ConfigError,
    ErrorKind.CONVERGENCE: ConvergenceError,
    ErrorKind.PHYSICS: ComponentSolveError,
}
"""The TANGO error raised for each kind of failure a module reports, in process or over REST."""


class ModuleContractError(RuntimeError):
    """A module in TANGO's process answered with something its kind's contract does not allow."""


@contextmanager
def tango_errors(model_name: str) -> Generator[None]:
    """Raise a module's own ``ModelError`` inside the block as the TANGO error of its kind.

    Raises:
        TangoError: The ``MODEL_ERROR_TYPES`` entry for the error's kind, with the error's message.
        ModuleContractError: The module reported a kind only the REST boundary may report.
    """
    try:
        yield
    except ModelError as error:
        error_type = MODEL_ERROR_TYPES.get(error.kind)
        if error_type is None:
            raise ModuleContractError(
                f"{model_name} raised {type(error).__name__} of kind {error.kind.value!r}; a module "
                f"reports only {sorted(kind.value for kind in MODEL_ERROR_TYPES)}.",
            ) from error
        raise error_type(str(error)) from error


@contextmanager
def module_call(model_name: str, model: object, log_level: LogLevel) -> Generator[None]:
    """Run one call into ``model`` at ``log_level``, raising its own errors as TANGO's (``tango_errors``)."""
    with logging_at(model, log_level), tango_errors(model_name):
        yield


def expect_message(answer: object, message_type: type[MessageT], model_name: str, operation: str) -> MessageT:
    """Return ``answer`` if it is the ``message_type`` the contract prescribes for ``operation``.

    Raises:
        ModuleContractError: ``answer`` is anything else.
    """
    if not isinstance(answer, message_type):
        raise ModuleContractError(
            f"{model_name}'s {operation} answered a {type(answer).__name__}, not the contract's "
            f"{message_type.__name__}.",
        )
    return answer


def refuse_model(module_name: str, model: object, interface: type) -> ConfigError:
    """Return the error for a module whose model lacks its kind's ``interface``."""
    return ConfigError(
        f"Module {module_name!r} builds a {type(model).__name__}, which does not implement "
        f"{interface.__name__}, the interface of its kind's contract.",
    )


class InProcessLoopBackend:
    """Reaches a subsurface-loop module in TANGO's process; implements ``LoopModelBackend``."""

    def __init__(
        self,
        model_name: str,
        model: SubsurfaceLoopModel,
        log_level: LogLevel = DEFAULT_MODULE_LOG_LEVEL,
    ) -> None:
        """Reach ``model``, naming it ``model_name`` in errors; it logs at ``log_level`` during each call."""
        self.model_name = model_name
        """The module's name, as errors give it."""
        self.log_level = log_level
        """How much the module logs during each call, whatever TANGO's own level."""
        self._model = model

    @classmethod
    def from_module(
        cls,
        module: SubsurfaceLoopModule,
        module_config: Path,
        log_level: LogLevel = DEFAULT_MODULE_LOG_LEVEL,
    ) -> InProcessLoopBackend:
        """Build ``module``'s model from its config file ``module_config`` and reach it, logging at ``log_level``.

        Raises:
            ConfigError: The module cannot read ``module_config``, or its model is no ``RepeatableModel``.
        """
        with tango_errors(module.name):
            model: object = module.create(module_config)
        if not isinstance(model, RepeatableModel):
            raise refuse_model(module.name, model, RepeatableModel)
        return cls(module.name, model, log_level)

    def describe(self, setup: LoopGeometry) -> LoopSettings:
        """Return the module's settings for ``setup``."""
        with module_call(self.model_name, self._model, self.log_level):
            settings = self._model.describe(setup)
        return expect_message(settings, LoopSettings, self.model_name, "describe")

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Start the module in ``run_dir``, keeping its own output files in ``output_dir`` if one is given."""
        with module_call(self.model_name, self._model, self.log_level):
            self._model.start(run_dir, output_dir)

    def trial(self, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Run one trial from the committed state at ``t_start`` (s) to ``t_end`` (s)."""
        with module_call(self.model_name, self._model, self.log_level):
            result = self._model.trial(t_start, t_end, inputs)
        return expect_message(result, LoopTrialResult, self.model_name, "trial")

    def commit(self) -> None:
        """Commit the last successful trial."""
        with module_call(self.model_name, self._model, self.log_level):
            self._model.commit()

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Return the module's diagnostics of its last successful trial; empty if it reports none."""
        if not isinstance(self._model, ReportsDiagnostics):
            return LoopTrialDiagnostics()
        with module_call(self.model_name, self._model, self.log_level):
            diagnostics = self._model.diagnostics()
        return expect_message(diagnostics, LoopTrialDiagnostics, self.model_name, "diagnostics")


class InProcessSurfacePlantBackend:
    """Reaches a surface-plant module in TANGO's process, as ``HttpSurfacePlantBackend`` reaches one on a server."""

    def __init__(
        self,
        model_name: str,
        model: SurfacePlantModel,
        log_level: LogLevel = DEFAULT_MODULE_LOG_LEVEL,
    ) -> None:
        """Reach ``model``, naming it ``model_name`` in errors; it logs at ``log_level`` during each call."""
        self.model_name = model_name
        """The module's name, as errors give it."""
        self.log_level = log_level
        """How much the module logs during each call, whatever TANGO's own level."""
        self._model = model
        self._settings: PlantSettings | None = None

    @classmethod
    def from_module(
        cls,
        module: SurfacePlantModule,
        module_config: Path,
        log_level: LogLevel = DEFAULT_MODULE_LOG_LEVEL,
    ) -> InProcessSurfacePlantBackend:
        """Build ``module``'s model from its config file ``module_config`` and reach it, logging at ``log_level``.

        Raises:
            ConfigError: The module cannot read ``module_config``, or its model is no ``StatelessModel``.
        """
        with tango_errors(module.name):
            model: object = module.create(module_config)
        if not isinstance(model, StatelessModel):
            raise refuse_model(module.name, model, StatelessModel)
        return cls(module.name, model, log_level)

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Return the module's settings for ``setup``: modes, inputs, validity.

        The settings of an earlier ``describe`` are forgotten first, so after a failed one
        ``evaluate`` and ``bounds`` refuse, as over REST, where the failed call leaves no session.
        """
        self._settings = None
        with module_call(self.model_name, self._model, self.log_level):
            answer = self._model.describe(setup)
        self._settings = expect_message(answer, PlantSettings, self.model_name, "describe")
        return self._settings

    def evaluate(self, points: OperatingPoints) -> PlantResults:
        """Evaluate a batch of operating points and return one result per point, in order.

        Raises:
            RuntimeError: ``describe`` has not been called.
            ModuleContractError: The module answered with anything but one result per point.
        """
        self._require_settings("evaluate")
        with module_call(self.model_name, self._model, self.log_level):
            answer = self._model.evaluate(points)
        results = expect_message(answer, PlantResults, self.model_name, "evaluate")
        if len(results.points) != len(points.points):
            raise ModuleContractError(
                f"{self.model_name}'s evaluate answered {len(results.points)} results for "
                f"{len(points.points)} operating points.",
            )
        return results

    def bounds(self) -> dict[PlantMode, list[InputRange]]:
        """Return the module's validity ranges by mode, in SI units, as it reported them at ``describe``.

        Raises:
            RuntimeError: ``describe`` has not been called.
        """
        return self._require_settings("bounds").validity

    def close(self) -> None:
        """Forget the module's settings; the model itself holds nothing to release."""
        self._settings = None

    def _require_settings(self, operation: str) -> PlantSettings:
        """Return the settings ``describe`` reported, or refuse ``operation`` before it."""
        if self._settings is None:
            raise RuntimeError(f"InProcessSurfacePlantBackend.{operation}() called before describe().")
        return self._settings
