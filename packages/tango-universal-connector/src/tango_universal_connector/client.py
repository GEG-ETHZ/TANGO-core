# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``HttpBackend``: TANGO's ``ModelBackend`` for a subsurface-loop model served over the REST API.

A wrapper reaches the model through the same four operations as in its own process:

=============  ====================================================================
``describe``   ``GET /v1/info`` (check the contract), then ``POST /v1/sessions``
``start``      nothing on the wire: the server starts the model on the first trial
``trial``      ``POST /v1/sessions/{session_id}/trial`` with a new trial id
``commit``     ``POST /v1/sessions/{session_id}/commit`` naming that trial id
=============  ====================================================================

``status`` and ``close`` exist only across a process boundary: the first resolves a commit
whose answer was lost, the second releases the session on the server. A session is also
released when nothing refers to its backend any more, or when the process exits. ``diagnostics``
returns what the model reports about its last trial beyond the loop's result: its profile
along the well and its own statistics, both optional (``LoopTrialDiagnostics``).

Every call is timed, together with the server's own share of it (``timing``); ``timings``
holds the totals by route, reported when the backend is released.
"""

from __future__ import annotations

import logging
import math
import time
import weakref
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from tango_core.core.errors import ConfigError
from tango_module_sdk.contract.envelope import (
    TIME_REL_TOL,
    CommitRequest,
    ContractSpec,
    ContractVersion,
    LogLevel,
    ServiceInfo,
    SessionCreated,
    SessionStatus,
)
from tango_module_sdk.contract.routes import (
    COMMIT,
    CREATE_SESSION,
    DELETE_SESSION,
    DIAGNOSTICS,
    INFO,
    LOG_LEVEL_PARAMETER,
    STATUS,
    TRIAL,
    Route,
)
from tango_module_sdk.contract.subsurface_loop import (
    SUBSURFACE_LOOP,
    LoopSessionCreated,
    LoopSettings,
    LoopSetup,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialRequest,
    LoopTrialResponse,
    LoopTrialResult,
)
from tango_module_sdk.timing import SERVER_TIMING_HEADER, server_seconds
from tango_universal_connector.errors import ExternalExecutionError, ExternalProtocolError, error_from_answer
from tango_universal_connector.timing import CallTimings, TimingLog

AnswerT = TypeVar("AnswerT", bound=BaseModel)
SessionCreatedT = TypeVar("SessionCreatedT", bound=SessionCreated[Any])

logger = logging.getLogger(__name__)

TRIAL_TIMEOUT_SECONDS = 3600.0
"""How long ``connect``'s client waits for an answer: one trial of a model like RAFT takes minutes."""
CONNECT_TIMEOUT_SECONDS = 10.0
"""How long ``connect``'s client waits to reach the server."""


def release_session(client: httpx.Client, session_id: str) -> None:
    """Release ``session_id`` on the server; a failure is logged, as this also runs when the process exits."""
    try:
        answer = client.request(DELETE_SESSION.method, DELETE_SESSION.path_for(session_id))
    except httpx.HTTPError as error:
        logger.warning("Could not release session %s on %s: %s", session_id, client.base_url, error)
        return
    if answer.is_error:
        logger.warning(
            "Could not release session %s on %s: HTTP %d %s",
            session_id,
            client.base_url,
            answer.status_code,
            answer.text[:200],
        )


def connect(server_url: str, log_level: LogLevel | None = None) -> HttpBackend:
    """Return a backend to the model server at ``server_url``, waiting up to an hour for each answer.

    The module logs at ``log_level`` during the backend's session; ``None``: the server's own level.
    """
    timeout = httpx.Timeout(TRIAL_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
    return HttpBackend(httpx.Client(base_url=server_url, timeout=timeout), log_level)


class SessionClient:
    """What every client of a model server shares: one session, timed calls, and errors mapped to TANGO's.

    The caller builds the ``httpx.Client``, with the server's base URL and the timeouts a
    call of its model needs. Connection failures and timeouts raise
    ``ExternalExecutionError``; answers that break the API raise ``ExternalProtocolError``;
    TANGO errors the model raised on the server are raised here with the same types. Each
    session it opens asks the module to log at ``log_level`` (``LOG_LEVEL_PARAMETER``).
    """

    def __init__(self, client: httpx.Client, log_level: LogLevel | None = None) -> None:
        """Send every request through ``client``; open sessions at ``log_level``, or the server's own if ``None``."""
        self._client = client
        self._log_level = log_level
        self._session_id: str | None = None
        # Releases the session on the server once, at close(), garbage collection or exit.
        self._release: weakref.finalize[[httpx.Client, str], SessionClient] | None = None
        self._timing_log = TimingLog()
        weakref.finalize(self, self._timing_log.report)

    @property
    def session_id(self) -> str | None:
        """The session on the server; ``None`` before ``describe`` and after ``close``."""
        return self._session_id

    @property
    def timings(self) -> Mapping[str, CallTimings]:
        """Every call so far and the server's share of its time, by route; reported when released."""
        return self._timing_log.by_route

    @property
    def read_timeout_seconds(self) -> float | None:
        """How long the client waits for an answer (s); ``None``: without limit."""
        return self._client.timeout.read

    def close(self) -> None:
        """Release the session on the server, with its model and run directory; without one, do nothing.

        The client forgets the session even if the server cannot be reached; that failure is
        logged (see ``release_session``), so ``close`` is safe in a ``finally`` block.
        """
        release = self._release
        self._release = None
        self._session_id = None
        if release is not None:
            release()

    def _open(
        self,
        contract: ContractSpec,
        setup: BaseModel,
        created_type: type[SessionCreatedT],
    ) -> SessionCreatedT:
        """Check the server speaks ``contract``, release any session held, and open one for ``setup``.

        Raises:
            ConfigError: The server speaks another contract, or a version this client cannot use.
        """
        info = self._call(INFO, ServiceInfo)
        served = (
            f"The server at {self._client.base_url} serves {info.model} under the {info.contract!r} contract"
        )
        if info.contract != contract.name:
            raise ConfigError(f"{served}; this client speaks {contract.name!r}.")
        version = ContractVersion.parse(info.contract_version)
        if not contract.version.accepts(version):
            advice = (
                "a newer minor version than this TANGO knows: update TANGO"
                if version.major == contract.version.major
                else "another major version: TANGO and the module need the same major version"
            )
            raise ConfigError(
                f"{served}, version {version}; this client speaks version {contract.version}. "
                f"That is {advice}.",
            )
        self.close()
        params = {} if self._log_level is None else {LOG_LEVEL_PARAMETER: self._log_level.value}
        created = self._call(CREATE_SESSION, created_type, body=setup, params=params)
        self._session_id = created.session_id
        self._release = weakref.finalize(self, release_session, self._client, created.session_id)
        return created

    def _require_session(self, operation: str) -> str:
        """Return the session id, or raise ``RuntimeError`` naming ``operation`` if there is none."""
        if self._session_id is None:
            raise RuntimeError(
                f"{type(self).__name__}.{operation}() called without a session; call describe() first.",
            )
        return self._session_id

    def _call(
        self,
        route: Route,
        answer_type: type[AnswerT],
        body: BaseModel | None = None,
        session_id: str | None = None,
        params: Mapping[str, str] | None = None,
    ) -> AnswerT:
        """Send one request to ``route``, inside ``session_id`` if given, and return its answer as ``answer_type``."""
        answer = self._send(route, body, session_id, params)
        try:
            return answer_type.model_validate_json(answer.content)
        except ValidationError as error:
            raise ExternalProtocolError(
                f"The answer to {route.label} does not match the API: {error}",
            ) from error

    def _send(
        self,
        route: Route,
        body: BaseModel | None = None,
        session_id: str | None = None,
        params: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send one request to ``route``, with query ``params`` if given, and return the answer.

        An error answer raises the matching error.
        """
        content = None if body is None else body.model_dump(mode="json")
        begun = time.perf_counter()
        try:
            answer = self._client.request(
                route.method,
                route.path_for(session_id),
                json=content,
                params=params,
            )
        except httpx.HTTPError as error:
            raise ExternalExecutionError(
                f"{route.label} failed on the way to or from the model's server "
                f"({type(error).__name__}): {error}",
            ) from error
        self._timing_log.record(
            route.label,
            time.perf_counter() - begun,
            server_seconds(answer.headers.get(SERVER_TIMING_HEADER)),
        )
        if answer.is_error:
            raise error_from_answer(route, answer)
        return answer


class HttpBackend(SessionClient):
    """Reaches a subsurface-loop model on a server through the REST API. Implements ``ModelBackend``."""

    def __init__(self, client: httpx.Client, log_level: LogLevel | None = None) -> None:
        """Send every request through ``client``; open sessions at ``log_level``, or the server's own if ``None``."""
        super().__init__(client, log_level)
        self._start_requested = False
        self._next_trial_id = 1
        self._pending_trial_id: int | None = None

    def describe(self, setup: LoopSetup) -> LoopSettings:
        """Open a session on the server for ``setup`` and return the model's effective settings.

        A session this backend already holds is released first. Nothing is started.

        Raises:
            ConfigError: The server speaks another contract, or a version this client cannot use.
        """
        created = self._open(SUBSURFACE_LOOP, setup, LoopSessionCreated)
        self._start_requested = False
        self._pending_trial_id = None
        return created.settings

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Allow trials; the server starts the model, in its own run directory, on the first trial.

        ``run_dir`` is not used: the model runs on its server.

        Raises:
            ConfigError: ``output_dir`` is given. A model reached over HTTP keeps its files on
                its server; fetching them is not part of this prototype.
            RuntimeError: ``describe`` has not opened a session.
        """
        del run_dir
        self._require_session("start")
        if output_dir is not None:
            raise ConfigError(
                f"A model reached over HTTP keeps its files on its server, so it cannot write them to "
                f"{output_dir}; leave the output directory unset for this model.",
            )
        self._start_requested = True

    def trial(self, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Run one trial on the server from the committed state at ``t_start`` (s) to ``t_end`` (s).

        A failure leaves no trial pending.

        Raises:
            RuntimeError: ``start`` has not run.
            ExternalProtocolError: The answer is for another trial.
        """
        session_id = self._require_session("trial")
        if not self._start_requested:
            raise RuntimeError("HttpBackend.trial() called before start().")
        self._pending_trial_id = None
        trial_id = self._next_trial_id
        self._next_trial_id += 1
        request = LoopTrialRequest(trial_id=trial_id, t_start=t_start, t_end=t_end, inputs=inputs)
        answer = self._call(TRIAL, LoopTrialResponse, body=request, session_id=session_id)
        if answer.trial_id != trial_id or not math.isclose(answer.t_end, t_end, rel_tol=TIME_REL_TOL):
            raise ExternalProtocolError(
                f"The server answered trial {trial_id}, ending at t = {t_end!r} s, with trial "
                f"{answer.trial_id}, ending at t = {answer.t_end!r} s.",
            )
        self._pending_trial_id = trial_id
        return answer.result

    def commit(self) -> None:
        """Commit the last successful trial.

        If the commit's answer is lost, the session's status decides: the commit stands if
        the server kept that trial, and the error is raised if it did not.

        Raises:
            RuntimeError: No trial is pending.
            ExternalExecutionError: The commit did not reach the model.
        """
        session_id = self._require_session("commit")
        trial_id = self._pending_trial_id
        if trial_id is None:
            raise RuntimeError("HttpBackend.commit() called with no trial to commit.")
        try:
            self._call(COMMIT, SessionStatus, body=CommitRequest(trial_id=trial_id), session_id=session_id)
        except ExternalExecutionError:
            if self.status().last_committed_trial_id != trial_id:
                raise
        self._pending_trial_id = None

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Return the model's profile along the well and its own statistics of the pending trial.

        Raises:
            ExternalProtocolError: No trial is pending, or the answer does not match the contract.
        """
        session_id = self._require_session("diagnostics")
        return self._call(DIAGNOSTICS, LoopTrialDiagnostics, session_id=session_id)

    def status(self) -> SessionStatus:
        """Return where the session stands on the server."""
        session_id = self._require_session("status")
        return self._call(STATUS, SessionStatus, session_id=session_id)

    def close(self) -> None:
        """Release the session on the server and forget the trial state; without a session, do nothing."""
        self._start_requested = False
        self._pending_trial_id = None
        super().close()
