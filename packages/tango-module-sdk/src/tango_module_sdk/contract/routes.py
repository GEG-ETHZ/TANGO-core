# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The REST API's routes, each named once: the SDK's server serves them and TANGO's clients request them.

A route inside a session holds ``{session_id}`` in its path; the server reads it as a path
parameter, and a client fills it in with ``Route.path_for``. Which routes a server offers
depends on its contract's trial mode: a repeatable model answers ``TRIAL``, ``COMMIT``,
``DIAGNOSTICS`` and ``STATUS``, a stateless one answers ``EVALUATE``.
"""

from __future__ import annotations

from dataclasses import dataclass
from http import HTTPMethod

SESSION_ID_PLACEHOLDER = "{session_id}"
"""Where the session's id goes in the path of a route inside a session."""

API_PREFIX = "/v1"
SESSIONS_PATH = f"{API_PREFIX}/sessions"
SESSION_PATH = f"{SESSIONS_PATH}/{SESSION_ID_PLACEHOLDER}"


@dataclass(frozen=True)
class Route:
    """One endpoint of the REST API: its HTTP method and its path."""

    method: HTTPMethod
    path: str

    @property
    def label(self) -> str:
        """The method and the path, as in ``GET /v1/info``; logs and timings name the route by it."""
        return f"{self.method} {self.path}"

    @property
    def in_session(self) -> bool:
        """Whether the route acts on one session, whose id its path holds."""
        return SESSION_ID_PLACEHOLDER in self.path

    def path_for(self, session_id: str | None) -> str:
        """Return the path to request: with ``session_id`` in its place for a route inside a session.

        Raises:
            ValueError: ``session_id`` is missing for a route inside a session, or given for
                one outside any session.
        """
        if session_id is None:
            if self.in_session:
                raise ValueError(f"{self.label} needs a session id.")
            return self.path
        if not self.in_session:
            raise ValueError(f"{self.label} is not inside a session.")
        return self.path.replace(SESSION_ID_PLACEHOLDER, session_id)


INFO = Route(HTTPMethod.GET, f"{API_PREFIX}/info")
"""Name the contract, its version and the model behind the server."""
CREATE_SESSION = Route(HTTPMethod.POST, SESSIONS_PATH)
"""Open a session for the contract's setup and report the model's settings."""
LOG_LEVEL_PARAMETER = "log_level"
"""``CREATE_SESSION``'s optional query parameter: the session's ``LogLevel``; without it, the server's own."""
DELETE_SESSION = Route(HTTPMethod.DELETE, SESSION_PATH)
"""Release the session, with its model and run directory."""

TRIAL = Route(HTTPMethod.POST, f"{SESSION_PATH}/trial")
"""Run one trial of a repeatable model from its committed state."""
COMMIT = Route(HTTPMethod.POST, f"{SESSION_PATH}/commit")
"""Commit a repeatable model's pending trial."""
DIAGNOSTICS = Route(HTTPMethod.GET, f"{SESSION_PATH}/diagnostics")
"""Report a repeatable model's own diagnostics of its pending trial."""
STATUS = Route(HTTPMethod.GET, f"{SESSION_PATH}/status")
"""Report where a repeatable model's session stands."""

EVALUATE = Route(HTTPMethod.POST, f"{SESSION_PATH}/evaluate")
"""Evaluate inputs with a stateless model."""
