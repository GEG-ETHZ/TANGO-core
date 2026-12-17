# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``HttpSurfacePlantBackend``: TANGO's side of the surface-plant contract, for a plant module on a server.

It offers the operations of the plant backend protocol in TANGO-core's RevORC design (PR #158):
``evaluate(points)`` and ``bounds()``, so TANGO's surface component reaches a plant module in its
own process, such as RevORC in its own environment, exactly as it would reach one in TANGO's
process. ``describe`` opens the session, naming the module's config file:

=============  ==========================================================================
``describe``   ``GET /v1/info`` (check the contract), then ``POST /v1/sessions``
``evaluate``   ``POST /v1/sessions/{session_id}/evaluate`` with a batch of operating points
``bounds``     nothing on the wire: the validity ranges the module reported at ``describe``
``close``      ``DELETE /v1/sessions/{session_id}``
=============  ==========================================================================
"""

from __future__ import annotations

import httpx

from tango_module_sdk.contract.envelope import LogLevel
from tango_module_sdk.contract.routes import EVALUATE
from tango_module_sdk.contract.surface_plant import (
    SURFACE_PLANT,
    InputRange,
    OperatingPoints,
    PlantEvaluateRequest,
    PlantEvaluateResponse,
    PlantMode,
    PlantResults,
    PlantSessionCreated,
    PlantSettings,
    PlantSetup,
)
from tango_universal_connector.client import CONNECT_TIMEOUT_SECONDS, TRIAL_TIMEOUT_SECONDS, SessionClient
from tango_universal_connector.errors import ExternalProtocolError


def connect_surface_plant(server_url: str, log_level: LogLevel | None = None) -> HttpSurfacePlantBackend:
    """Return a backend to the plant module's server at ``server_url``, waiting up to an hour for each answer.

    The module logs at ``log_level`` during the backend's session; ``None``: the server's own level.
    """
    timeout = httpx.Timeout(TRIAL_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
    return HttpSurfacePlantBackend(httpx.Client(base_url=server_url, timeout=timeout), log_level)


class HttpSurfacePlantBackend(SessionClient):
    """Reaches a surface-plant module on a server through the REST API.

    Errors are those of every connector client (``SessionClient``): TANGO's own for the model's
    failures, ``ExternalExecutionError`` and ``ExternalProtocolError`` for the boundary's.
    """

    def __init__(self, client: httpx.Client, log_level: LogLevel | None = None) -> None:
        """Send every request through ``client``; open sessions at ``log_level``, or the server's own if ``None``."""
        super().__init__(client, log_level)
        self._settings: PlantSettings | None = None

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Open a session for ``setup`` and return the module's settings: modes, inputs, validity.

        A session this backend already holds is released first.

        Raises:
            ConfigError: The server speaks another contract or a version this client cannot use,
                or the module cannot read the config file ``setup`` names.
        """
        created = self._open(SURFACE_PLANT, setup, PlantSessionCreated)
        self._settings = created.settings
        return created.settings

    def evaluate(self, points: OperatingPoints) -> PlantResults:
        """Evaluate a batch of operating points on the server and return one result per point, in order.

        Raises:
            RuntimeError: ``describe`` has not opened a session.
            ExternalProtocolError: The answer does not hold one result per point.
        """
        session_id = self._require_session("evaluate")
        request = PlantEvaluateRequest(inputs=points)
        answer = self._call(EVALUATE, PlantEvaluateResponse, body=request, session_id=session_id)
        if len(answer.result.points) != len(points.points):
            raise ExternalProtocolError(
                f"The answer to {EVALUATE.label} holds {len(answer.result.points)} results for "
                f"{len(points.points)} operating points.",
            )
        return answer.result

    def bounds(self) -> dict[PlantMode, list[InputRange]]:
        """Return the module's validity ranges by mode, in SI units, as it reported them at ``describe``.

        Raises:
            RuntimeError: ``describe`` has not opened a session.
        """
        self._require_session("bounds")
        if self._settings is None:
            raise RuntimeError("HttpSurfacePlantBackend.bounds() called before describe().")
        return self._settings.validity

    def close(self) -> None:
        """Release the session on the server and forget the module's settings; without one, do nothing."""
        self._settings = None
        super().close()
