# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Errors across the process boundary, in both directions, on TANGO's side (this module imports tango-core).

A server for TANGO's own backends reports a TANGO error raised by its model as an
``ErrorKind`` (``tango_error_kind``); the client raises the matching TANGO error, so an orchestrator sees the same exception types as with
a model in its own process. Failures of the boundary itself are not TANGO errors:
``ExternalExecutionError`` and ``ExternalProtocolError`` derive from ``RuntimeError``, so
no orchestrator or optimizer mistakes an unreachable server for an infeasible design.
"""

from __future__ import annotations

import httpx
from pydantic import ValidationError

from tango_core.core.errors import ConfigError, ConvergenceError, TangoError
from tango_core.external.in_process import MODEL_ERROR_TYPES
from tango_module_sdk.contract.envelope import ErrorKind, ErrorResponse
from tango_module_sdk.contract.routes import Route

MAX_ECHOED_BODY_CHARS = 500
"""How much of an answer that is not the API's error body an error message repeats."""


class ExternalExecutionError(RuntimeError):
    """The model's server could not be reached, timed out, or failed outside the model's physics."""


class ExternalProtocolError(RuntimeError):
    """A request or an answer broke the API: malformed, out of order, or for an unknown session."""


ERROR_TYPES: dict[ErrorKind, type[Exception]] = {
    **MODEL_ERROR_TYPES,
    ErrorKind.PROTOCOL: ExternalProtocolError,
    ErrorKind.INFRASTRUCTURE: ExternalExecutionError,
}
"""The exception the client raises for each kind of error the server reports: a module's failures as
in process (``MODEL_ERROR_TYPES``), the boundary's as its own."""


def tango_error_kind(error: Exception) -> ErrorKind | None:
    """Return the kind under which a server reports a TANGO error its model raised; ``None`` for any other.

    The SDK server's ``classify_error`` for servers that run TANGO's own backends, such as RAFT's.
    """
    if isinstance(error, ConfigError):
        return ErrorKind.CONFIGURATION
    if isinstance(error, ConvergenceError):
        return ErrorKind.CONVERGENCE
    if isinstance(error, TangoError):
        return ErrorKind.PHYSICS
    return None


def error_from_answer(route: Route, answer: httpx.Response) -> Exception:
    """Return the exception the client raises for an error answer to a request to ``route``."""
    try:
        body = ErrorResponse.model_validate_json(answer.content)
    except ValidationError:
        text = answer.text[:MAX_ECHOED_BODY_CHARS]
        if answer.is_server_error:
            return ExternalExecutionError(f"{route.label} failed with HTTP {answer.status_code}: {text}")
        return ExternalProtocolError(
            f"{route.label} was refused with HTTP {answer.status_code}, without the API's error body: {text}",
        )
    return ERROR_TYPES[body.error.kind](body.error.message)
