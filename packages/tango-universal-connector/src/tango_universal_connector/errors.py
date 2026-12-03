# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Errors across the process boundary, in both directions.

The server reports a TANGO error raised by its model as an ``ErrorKind``; the client
raises the matching TANGO error, so an orchestrator sees the same exception types as with
a model in its own process. Failures of the boundary itself are not TANGO errors:
``ExternalExecutionError`` and ``ExternalProtocolError`` derive from ``RuntimeError``, so
no orchestrator or optimizer mistakes an unreachable server for an infeasible design.
"""

from __future__ import annotations

import httpx
from pydantic import ValidationError

from tango_core.core.errors import ComponentSolveError, ConfigError, ConvergenceError, TangoError
from tango_universal_connector.wire import ErrorKind, ErrorResponse

MAX_ECHOED_BODY_CHARS = 500
"""How much of an answer that is not the API's error body an error message repeats."""


class ExternalExecutionError(RuntimeError):
    """The model's server could not be reached, timed out, or failed outside the model's physics."""


class ExternalProtocolError(RuntimeError):
    """A request or an answer broke the API: malformed, out of order, or for an unknown session."""


ERROR_TYPES: dict[ErrorKind, type[Exception]] = {
    ErrorKind.CONFIGURATION: ConfigError,
    ErrorKind.CONVERGENCE: ConvergenceError,
    ErrorKind.PHYSICS: ComponentSolveError,
    ErrorKind.PROTOCOL: ExternalProtocolError,
    ErrorKind.INFRASTRUCTURE: ExternalExecutionError,
}
"""The exception the client raises for each kind of error the server reports."""


def error_kind(error: TangoError) -> ErrorKind:
    """Return the kind under which the server reports a TANGO error its model raised."""
    if isinstance(error, ConfigError):
        return ErrorKind.CONFIGURATION
    if isinstance(error, ConvergenceError):
        return ErrorKind.CONVERGENCE
    return ErrorKind.PHYSICS


def error_from_answer(method: str, path: str, answer: httpx.Response) -> Exception:
    """Return the exception the client raises for an error answer to ``method path``."""
    try:
        body = ErrorResponse.model_validate_json(answer.content)
    except ValidationError:
        text = answer.text[:MAX_ECHOED_BODY_CHARS]
        if answer.is_server_error:
            return ExternalExecutionError(f"{method} {path} failed with HTTP {answer.status_code}: {text}")
        return ExternalProtocolError(
            f"{method} {path} was refused with HTTP {answer.status_code}, "
            f"without the API's error body: {text}",
        )
    return ERROR_TYPES[body.error.kind](body.error.message)
