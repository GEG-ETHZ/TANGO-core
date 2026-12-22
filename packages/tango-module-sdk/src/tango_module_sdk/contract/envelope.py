# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The envelope every contract shares: sessions, trials, evaluations, a session's status, and errors.

A contract is the set of messages for one type of model (``ContractSpec``); the envelope carries
them, generic in the contract's message types, so one server and one client serve every
contract. Every message is frozen, refuses unknown fields and non-finite numbers, and gives
its field docstrings to the generated OpenAPI document, as TANGO's own messages do.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Generic, Self, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

MESSAGE_CONFIG = ConfigDict(frozen=True, allow_inf_nan=False, extra="forbid", use_attribute_docstrings=True)
"""Shared by every message: frozen, finite, no unknown fields, field docstrings in the schema."""
TIME_REL_TOL = 1e-12
"""Relative tolerance for two times (s) to count as the same, as in RAFT's coupling API."""

PARENT_FOLDER = ".."
"""The path part that would climb out of a module's template folder."""


def inside_template_folder(name: str) -> str:
    """Return ``name`` if it names a file inside a template folder: relative, ``/``-separated, no ``..``.

    Raises:
        ValueError: ``name`` is absolute, uses a backslash, or climbs out of the folder.
    """
    path = PurePosixPath(name)
    if path.is_absolute() or "\\" in name or PARENT_FOLDER in path.parts:
        raise ValueError(
            f"a template is named relative to the module's template folder, with '/' and without "
            f"{PARENT_FOLDER!r}; got {name!r}",
        )
    return name


TemplateName = Annotated[str, Field(min_length=1), AfterValidator(inside_template_folder)]
"""A file in a module's template folder, which TANGO names and the module reads; for example
``config_example_AGS_coupled_single.yaml``, or ``ags/config.yaml`` in a subfolder."""

SettingsT = TypeVar("SettingsT", bound=BaseModel)
InputsT = TypeVar("InputsT", bound=BaseModel)
ResultT = TypeVar("ResultT", bound=BaseModel)


class TrialMode(StrEnum):
    """How a model's calls relate to its state; the names of TANGO-core's design (PR #165)."""

    REPEATABLE = "repeatable"
    """Each trial restarts from the committed state; a commit makes the pending trial final."""
    STATELESS = "stateless"
    """No state between calls; any evaluation can be repeated and nothing is committed."""


CONTRACT_VERSION_PATTERN = r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$"
"""A contract's version as text: ``MAJOR.MINOR``, two whole numbers without leading zeros."""


@dataclass(frozen=True)
class ContractVersion:
    """A contract's version, ``MAJOR.MINOR``.

    A minor version only adds optional fields to what the module answers; anything else (a field
    changed or removed, or anything added to what TANGO sends) is a new major version. Messages
    refuse unknown fields, so a client accepts a server of its own major and no newer minor: an
    older minor only lacks optional answer fields, a newer one may answer fields the client does
    not know.
    """

    major: int
    minor: int

    @classmethod
    def parse(cls, text: str) -> ContractVersion:
        """Return the version ``text`` names, as in ``"2.0"``.

        Raises:
            ValueError: ``text`` is not two whole numbers joined by a dot.
        """
        found = re.fullmatch(CONTRACT_VERSION_PATTERN, text)
        if found is None:
            raise ValueError(f"A contract version is MAJOR.MINOR, as in '2.0'; got {text!r}.")
        return cls(int(found.group(1)), int(found.group(2)))

    def accepts(self, served: ContractVersion) -> bool:
        """Whether a client of this version can use a server of ``served``: same major, no newer minor."""
        return served.major == self.major and served.minor <= self.minor

    def __str__(self) -> str:
        """The version as text, as in ``"2.0"``."""
        return f"{self.major}.{self.minor}"


@dataclass(frozen=True)
class ContractSpec:
    """One contract: its name and version, how its model's calls relate to state, and its messages."""

    name: str
    """The contract's name, for example ``"subsurface-loop"``."""
    version: ContractVersion
    """Its version; a client accepts a server of its major and no newer minor (``ContractVersion.accepts``)."""
    trial_mode: TrialMode
    """``REPEATABLE`` models answer trials and commits, ``STATELESS`` ones evaluations."""
    setup: type[BaseModel]
    """What a client sends to open a session."""
    settings: type[BaseModel]
    """What the model reports back when the session opens."""
    inputs: type[BaseModel]
    """What one trial or evaluation sends."""
    result: type[BaseModel]
    """What it answers."""


class ServiceInfo(BaseModel):
    """What a server serves: ``GET /v1/info``."""

    model_config = MESSAGE_CONFIG

    contract: str
    """The contract the server speaks, for example ``"subsurface-loop"``."""
    contract_version: Annotated[str, StringConstraints(pattern=CONTRACT_VERSION_PATTERN)]
    """The version of that contract, ``MAJOR.MINOR``."""
    model: str
    """The model behind the server, in error messages, for example ``"RAFT"``."""
    trial_mode: TrialMode
    """How the model's calls relate to its state."""


class SessionCreated(BaseModel, Generic[SettingsT]):
    """A new session and the model's effective settings: the answer to ``POST /v1/sessions``."""

    model_config = MESSAGE_CONFIG

    session_id: str
    """The session's id, in the path of every later request."""
    settings: SettingsT
    """What the model is set up for, as its in-process ``describe`` reports it."""


class TrialRequest(BaseModel, Generic[InputsT]):
    """One trial from the committed state: ``POST /v1/sessions/{session_id}/trial`` (repeatable models)."""

    model_config = MESSAGE_CONFIG

    trial_id: int = Field(ge=1)
    """Chosen by the client, new for every trial of the session; the commit names it."""
    t_start: float = Field(ge=0.0)
    """Start of the trial (s): the session's committed time."""
    t_end: float
    """End of the trial (s), after ``t_start``."""
    inputs: InputsT
    """What the model holds at its boundary during the trial."""

    @model_validator(mode="after")
    def check_window(self) -> Self:
        """Refuse a trial that does not move forward in time."""
        if self.t_end <= self.t_start:
            raise ValueError(f"t_end ({self.t_end!r} s) must be after t_start ({self.t_start!r} s).")
        return self


class TrialResponse(BaseModel, Generic[ResultT]):
    """The result of one trial, which is now the session's pending trial."""

    model_config = MESSAGE_CONFIG

    trial_id: int
    """The trial's id, as the request gave it."""
    t_end: float
    """End of the trial (s), as the request gave it."""
    result: ResultT
    """What the model answers at its boundary."""


class CommitRequest(BaseModel):
    """Commit the pending trial: ``POST /v1/sessions/{session_id}/commit`` (repeatable models).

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


class EvaluateRequest(BaseModel, Generic[InputsT]):
    """One evaluation: ``POST /v1/sessions/{session_id}/evaluate`` (stateless models).

    A stateless model keeps nothing between calls, so an evaluation has no id, no time and no
    commit, and sending it again gives the same answer.
    """

    model_config = MESSAGE_CONFIG

    inputs: InputsT
    """What the model evaluates."""


class EvaluateResponse(BaseModel, Generic[ResultT]):
    """The answer to one evaluation."""

    model_config = MESSAGE_CONFIG

    result: ResultT
    """What the model answers."""


class LogLevel(StrEnum):
    """How much a module logs, which TANGO sets when it opens a session (``LOG_LEVEL_PARAMETER``).

    The names are Python's logging levels; the module decides what each means for its model,
    for example RAFT's console verbosity.
    """

    DEBUG = "DEBUG"
    """Everything the module and its model report."""
    INFO = "INFO"
    """Progress, such as one line per internal step."""
    WARNING = "WARNING"
    """Only what may be wrong."""
    ERROR = "ERROR"
    """Only failures."""


class ErrorKind(StrEnum):
    """What failed, so the client can raise the matching error in TANGO."""

    CONFIGURATION = "configuration"
    """The model's setup is invalid or disagrees with TANGO's (``ConfigError``)."""
    CONVERGENCE = "convergence"
    """The model's solver did not converge (``ConvergenceError``)."""
    PHYSICS = "physics"
    """Any other failure of the model on this call (``ComponentSolveError``)."""
    PROTOCOL = "protocol"
    """The request broke the API: malformed, out of order, or for an unknown session."""
    INFRASTRUCTURE = "infrastructure"
    """The server or the model failed outside its physics: a crash, an exception no kind covers."""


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


class ModelError(Exception):
    """A failure of the model a server reports under a kind, for model adapters that do not use TANGO."""

    kind = ErrorKind.PHYSICS
    """The kind the server reports this error under."""


class ModelConfigurationError(ModelError):
    """The model's setup is invalid, or its config file is missing or wrong."""

    kind = ErrorKind.CONFIGURATION


class ModelConvergenceError(ModelError):
    """The model's solver did not converge."""

    kind = ErrorKind.CONVERGENCE


class ModelPhysicsError(ModelError):
    """The model failed on these inputs for a physical reason."""

    kind = ErrorKind.PHYSICS
