# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The REST API's envelope: what wraps TANGO's loop messages on the wire.

The loop's own messages (``LoopGeometry``, ``LoopSettings``, ``LoopTrialInputs``,
``LoopTrialResult``) are TANGO-core's, used unchanged, so the API and the in-process path
validate the same values with the same rules. This module adds only what a process
boundary needs: the contract a server speaks, sessions, trial ids, a session's status, and
errors. Each model keeps TANGO's ``MESSAGE_CONFIG``: frozen, no extra fields, no NaN or
infinity, and field docstrings as descriptions in the generated OpenAPI document.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, model_validator

from tango_core.external.loop_messages import MESSAGE_CONFIG, LoopSettings, LoopTrialInputs, LoopTrialResult
from tango_core.external.model_wrapper import TrialMode

CONTRACT = "subsurface-loop"
"""The physics contract this API carries: TANGO's loop messages."""
CONTRACT_VERSION = "1"
"""The contract's version; a server and a client must speak the same one."""
TIME_REL_TOL = 1e-12
"""Relative tolerance for two times (s) to count as the same, as in RAFT's coupling API."""


class ServiceInfo(BaseModel):
    """What a server serves: ``GET /v1/info``."""

    model_config = MESSAGE_CONFIG

    contract: str
    """The physics contract the server speaks, for example ``"subsurface-loop"``."""
    contract_version: str
    """The version of that contract."""
    model: str
    """The model behind the server, in error messages, for example ``"RAFT"``."""
    trial_mode: TrialMode
    """How the model's trials relate to its committed state."""


class SessionCreated(BaseModel):
    """A new session and the model's effective settings: the answer to ``POST /v1/sessions``."""

    model_config = MESSAGE_CONFIG

    session_id: str
    """The session's id, in the path of every later request."""
    settings: LoopSettings
    """What the model is set up for, as the in-process ``describe`` reports it."""


class TrialRequest(BaseModel):
    """One trial from the committed state: ``POST /v1/sessions/{session_id}/trial``."""

    model_config = MESSAGE_CONFIG

    trial_id: int = Field(ge=1)
    """Chosen by the client, new for every trial of the session; the commit names it."""
    t_start: float = Field(ge=0.0)
    """Start of the trial (s): the session's committed time."""
    t_end: float
    """End of the trial (s), after ``t_start``."""
    inputs: LoopTrialInputs
    """What the loop holds at its wellheads during the trial."""

    @model_validator(mode="after")
    def check_window(self) -> Self:
        """Refuse a trial that does not move forward in time."""
        if self.t_end <= self.t_start:
            raise ValueError(f"t_end ({self.t_end!r} s) must be after t_start ({self.t_start!r} s).")
        return self


class TrialResponse(BaseModel):
    """The result of one trial, which is now the session's pending trial."""

    model_config = MESSAGE_CONFIG

    trial_id: int
    """The trial's id, as the request gave it."""
    t_end: float
    """End of the trial (s), as the request gave it."""
    result: LoopTrialResult
    """What the loop delivers at its wellheads."""


class CommitRequest(BaseModel):
    """Commit the pending trial: ``POST /v1/sessions/{session_id}/commit``.

    Sending the commit of the last committed trial again changes nothing, so a client
    whose commit response was lost can send it again or ask for the session's status.
    """

    model_config = MESSAGE_CONFIG

    trial_id: int = Field(ge=1)
    """The id of the trial to commit: the session's pending trial."""


class SessionStatus(BaseModel):
    """Where a session stands: ``GET /v1/sessions/{session_id}/status``, and the answer to a commit."""

    model_config = MESSAGE_CONFIG

    started: bool
    """Whether the model has started; it starts on the session's first trial."""
    committed_time: float
    """Time (s) of the committed state; the next trial starts here."""
    pending_trial_id: int | None
    """The last successful trial since the last commit; ``None`` if there is none."""
    last_committed_trial_id: int | None
    """The trial the last commit kept; ``None`` before the first commit."""


class ErrorKind(StrEnum):
    """What failed, so the client can raise the matching error in TANGO."""

    CONFIGURATION = "configuration"
    """The model's setup is invalid or disagrees with TANGO's (``ConfigError``)."""
    CONVERGENCE = "convergence"
    """The model's solver did not converge on this trial (``ConvergenceError``)."""
    PHYSICS = "physics"
    """Any other failure of the model on this trial (``ComponentSolveError``)."""
    PROTOCOL = "protocol"
    """The request broke the API: malformed, out of order, or for an unknown session."""
    INFRASTRUCTURE = "infrastructure"
    """The server or the model failed outside its physics: a crash, an exception TANGO does not define."""


class ErrorBody(BaseModel):
    """One error."""

    model_config = MESSAGE_CONFIG

    kind: ErrorKind
    """What failed."""
    message: str
    """What happened, in words a user can act on."""


class ErrorResponse(BaseModel):
    """The body of every error the server answers with."""

    model_config = MESSAGE_CONFIG

    error: ErrorBody
    """The error."""
