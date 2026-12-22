# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The SDK server's sessions: one in-process model each, and the rules a client must follow.

A session holds one model of the server's contract. For a repeatable model (RAFT) the registry
enforces the lifecycle a wrapper follows in TANGO's own process, so a client that breaks it gets
a protocol error instead of reaching the model: a trial starts at the committed time, and only
the pending trial can be committed. A stateless model is only evaluated. Nothing here imports
tango-core.
"""

from __future__ import annotations

import math
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from http import HTTPStatus
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from tango_module_sdk.contract.envelope import (
    TIME_REL_TOL,
    ContractSpec,
    EvaluateRequest,
    EvaluateResponse,
    LogLevel,
    SessionCreated,
    SessionStatus,
    TrialMode,
    TrialRequest,
    TrialResponse,
)
from tango_module_sdk.module_logging import logging_at

SetupT_contra = TypeVar("SetupT_contra", contravariant=True)
SettingsT_co = TypeVar("SettingsT_co", covariant=True)
InputsT_contra = TypeVar("InputsT_contra", contravariant=True)
ResultT_co = TypeVar("ResultT_co", covariant=True)

RUN_DIR_PREFIX = "tango_module_session_"
"""Prefix of each session's temporary run directory."""


@runtime_checkable
class RepeatableModel(Protocol[SetupT_contra, SettingsT_co, InputsT_contra, ResultT_co]):
    """A model whose trials restart from its committed state (TANGO's ``ModelBackend``, such as RAFT's)."""

    def describe(self, setup: SetupT_contra) -> SettingsT_co:
        """Read the model's configuration for ``setup`` and report its effective settings."""
        ...

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Start the model in ``run_dir``."""
        ...

    def trial(self, t_start: float, t_end: float, inputs: InputsT_contra) -> ResultT_co:
        """Run one trial from the committed state at ``t_start`` (s) to ``t_end`` (s)."""
        ...

    def commit(self) -> None:
        """Make the last successful trial the committed state."""
        ...


@runtime_checkable
class StatelessModel(Protocol[SetupT_contra, SettingsT_co, InputsT_contra, ResultT_co]):
    """A model that keeps nothing between calls: any evaluation can be repeated."""

    def describe(self, setup: SetupT_contra) -> SettingsT_co:
        """Read the model's configuration for ``setup`` and report its effective settings."""
        ...

    def evaluate(self, inputs: InputsT_contra) -> ResultT_co:
        """Evaluate ``inputs`` and return the result."""
        ...


AnyModel = RepeatableModel[Any, Any, Any, Any] | StatelessModel[Any, Any, Any, Any]
"""A model of either contract; the contract's trial mode says which."""
ModelFactory = Callable[[], AnyModel]
"""Builds the model for one new session."""


@runtime_checkable
class ReportsDiagnostics(Protocol):
    """A model that reports its own diagnostics of its last successful trial, as a message (RAFT does)."""

    def diagnostics(self) -> BaseModel:
        """Return the model's diagnostics of its last successful trial."""
        ...


class ProtocolViolationError(Exception):
    """A request breaks the API: for an unknown session, or out of order."""

    def __init__(self, status_code: HTTPStatus, message: str) -> None:
        """Hold the HTTP status the server answers with and what was wrong."""
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class PendingTrial:
    """A successful trial that has not been committed."""

    trial_id: int
    """The id the client gave the trial."""
    t_end: float
    """End of the trial (s): the committed time once it is committed."""


@dataclass(frozen=True)
class Session:
    """One client's model and where it stands."""

    model: AnyModel
    """The in-process model."""
    run_dir: TemporaryDirectory[str] | None = None
    """A repeatable model's run directory, removed with the session; ``None`` until the model starts."""
    committed_time: float = 0.0
    """Time (s) of the committed state."""
    pending: PendingTrial | None = None
    """The last successful trial since the last commit."""
    last_committed_trial_id: int | None = None
    """The trial the last commit kept."""
    last_trial_id: int = 0
    """The id of the last trial requested, successful or not; the next one must be larger."""
    log_level: LogLevel | None = None
    """The module's log level during this session's calls; ``None``: the server's own."""

    def status(self) -> SessionStatus:
        """Return where this session stands, as the API reports it."""
        return SessionStatus(
            started=self.run_dir is not None,
            committed_time=self.committed_time,
            pending_trial_id=None if self.pending is None else self.pending.trial_id,
            last_committed_trial_id=self.last_committed_trial_id,
        )


class SessionRegistry:
    """The server's sessions, by id.

    One lock serialises every request, so one model call runs at a time across all
    sessions, and a status request waits for a running trial. Enough for a prototype.
    """

    def __init__(self, model_factory: ModelFactory, contract: ContractSpec) -> None:
        """Build each new session's model with ``model_factory``; its messages are ``contract``'s."""
        self._model_factory = model_factory
        self._contract = contract
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def create(self, setup: BaseModel, log_level: LogLevel | None = None) -> SessionCreated[Any]:
        """Open a session for ``setup`` and return the model's effective settings; starts nothing.

        The model logs at ``log_level`` during every call of the session (``logging_at``);
        ``None`` leaves the server's own level.
        """
        with self._lock:
            model = self._model_factory()
            with logging_at(model, log_level):
                settings = model.describe(setup)
            session_id = uuid.uuid4().hex
            self._sessions[session_id] = Session(model=model, log_level=log_level)
            # Typed Any here; the route's answer type is the contract's, and FastAPI validates against it.
            return SessionCreated[Any](session_id=session_id, settings=settings)

    def trial(self, session_id: str, request: TrialRequest[Any]) -> TrialResponse[Any]:
        """Run one trial from the committed state, starting the model first if this is the first trial.

        The model runs from the session's committed time, which ``request.t_start`` matches
        within ``TIME_REL_TOL``.

        Raises:
            ProtocolViolationError: The session is unknown, the trial id is not new, or the trial
                does not start at the committed time.
        """
        with self._lock:
            session = self._get(session_id)
            check_trial(session, request)
            session = replace(session, pending=None, last_trial_id=request.trial_id)
            self._sessions[session_id] = session
            with logging_at(session.model, session.log_level):
                session = self._started(session)
                self._sessions[session_id] = session
                model = self._repeatable(session)
                result = model.trial(session.committed_time, request.t_end, request.inputs)
            answer = TrialResponse[Any](trial_id=request.trial_id, t_end=request.t_end, result=result)
            pending = PendingTrial(trial_id=request.trial_id, t_end=request.t_end)
            self._sessions[session_id] = replace(session, pending=pending)
            return answer

    def commit(self, session_id: str, trial_id: int) -> SessionStatus:
        """Commit the pending trial ``trial_id``; committing the last committed trial again changes nothing.

        Raises:
            ProtocolViolationError: The session is unknown, or ``trial_id`` is neither pending
                nor last committed.
        """
        with self._lock:
            session = self._get(session_id)
            pending = session.pending
            if pending is not None and pending.trial_id == trial_id:
                with logging_at(session.model, session.log_level):
                    self._repeatable(session).commit()
                session = replace(
                    session,
                    committed_time=pending.t_end,
                    pending=None,
                    last_committed_trial_id=trial_id,
                )
                self._sessions[session_id] = session
                return session.status()
            if trial_id == session.last_committed_trial_id:
                return session.status()
            pending_text = (
                "no trial is pending" if pending is None else f"trial {pending.trial_id} is pending"
            )
            raise ProtocolViolationError(
                HTTPStatus.CONFLICT,
                f"Trial {trial_id} cannot be committed: {pending_text}.",
            )

    def evaluate(self, session_id: str, request: EvaluateRequest[Any]) -> EvaluateResponse[Any]:
        """Evaluate ``request.inputs`` with the session's stateless model.

        Raises:
            ProtocolViolationError: The session is unknown.
        """
        with self._lock:
            session = self._get(session_id)
            model = session.model
            if not isinstance(model, StatelessModelCheck):
                raise ProtocolViolationError(
                    HTTPStatus.CONFLICT,
                    "This server's model is not stateless; send trials.",
                )
            with logging_at(model, session.log_level):
                result = model.evaluate(request.inputs)
            return EvaluateResponse[Any](result=result)

    def diagnostics(self, session_id: str) -> BaseModel | None:
        """Return the model's own diagnostics of the pending trial; ``None`` if the model reports none.

        Raises:
            ProtocolViolationError: The session is unknown (404), or no trial is pending (409).
        """
        with self._lock:
            session = self._get(session_id)
            if session.pending is None:
                raise ProtocolViolationError(
                    HTTPStatus.CONFLICT,
                    "There are no diagnostics to report: no trial is pending.",
                )
            if not isinstance(session.model, ReportsDiagnostics):
                return None
            with logging_at(session.model, session.log_level):
                return session.model.diagnostics()

    def status(self, session_id: str) -> SessionStatus:
        """Return where the session stands.

        Raises:
            ProtocolViolationError: The session is unknown.
        """
        with self._lock:
            return self._get(session_id).status()

    def delete(self, session_id: str) -> None:
        """Release the session, with its model and run directory.

        Releasing a session the server does not hold changes nothing, so a client can release
        a session the server has already lost, after a restart for example.
        """
        with self._lock:
            session = self._sessions.pop(session_id, None)
            if session is not None and session.run_dir is not None:
                session.run_dir.cleanup()

    def _get(self, session_id: str) -> Session:
        """Return the session, or raise ``ProtocolViolationError`` (404) if there is none with this id."""
        session = self._sessions.get(session_id)
        if session is None:
            raise ProtocolViolationError(
                HTTPStatus.NOT_FOUND,
                f"There is no session {session_id!r} on this server.",
            )
        return session

    def _repeatable(self, session: Session) -> RepeatableModel[Any, Any, Any, Any]:
        """Return the session's model as a repeatable one, or raise ``ProtocolViolationError`` (409)."""
        model = session.model
        if self._contract.trial_mode is not TrialMode.REPEATABLE or not isinstance(
            model,
            RepeatableModelCheck,
        ):
            raise ProtocolViolationError(
                HTTPStatus.CONFLICT,
                "This server's model is stateless; send evaluations.",
            )
        return model

    def _started(self, session: Session) -> Session:
        """Return ``session`` with its model started in a new run directory, unless it has started."""
        if session.run_dir is not None:
            return session
        model = self._repeatable(session)
        run_dir = TemporaryDirectory(prefix=RUN_DIR_PREFIX)
        try:
            model.start(Path(run_dir.name), None)
        except BaseException:
            run_dir.cleanup()
            raise
        return replace(session, run_dir=run_dir)


@runtime_checkable
class RepeatableModelCheck(Protocol):
    """A repeatable model's methods, checked at run time (a generic protocol cannot be)."""

    def describe(self, setup: Any) -> Any:
        """Report the model's effective settings."""
        ...

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Start the model."""
        ...

    def trial(self, t_start: float, t_end: float, inputs: Any) -> Any:
        """Run one trial."""
        ...

    def commit(self) -> None:
        """Commit the last trial."""
        ...


@runtime_checkable
class StatelessModelCheck(Protocol):
    """A stateless model's methods, checked at run time."""

    def describe(self, setup: Any) -> Any:
        """Report the model's effective settings."""
        ...

    def evaluate(self, inputs: Any) -> Any:
        """Evaluate inputs."""
        ...


def check_trial(session: Session, request: TrialRequest[Any]) -> None:
    """Raise ``ProtocolViolationError`` (409) if ``request`` reuses a trial id or starts at another time."""
    if request.trial_id <= session.last_trial_id:
        raise ProtocolViolationError(
            HTTPStatus.CONFLICT,
            f"Trial id {request.trial_id} was already used in this session; the next must be larger "
            f"than {session.last_trial_id}.",
        )
    if not math.isclose(request.t_start, session.committed_time, rel_tol=TIME_REL_TOL):
        raise ProtocolViolationError(
            HTTPStatus.CONFLICT,
            f"Trial {request.trial_id} starts at t = {request.t_start!r} s, but the session's "
            f"committed time is {session.committed_time!r} s.",
        )
