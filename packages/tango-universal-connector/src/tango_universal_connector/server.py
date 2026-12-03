# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The reference server: any in-process ``ModelBackend`` of the subsurface loop, served over the REST API.

The request and answer bodies are TANGO's loop messages inside the envelope of
``tango_universal_connector.wire``, so the OpenAPI document FastAPI generates (``/openapi.json``,
``/docs``) describes TANGO's own message models, field docstrings included. Every error
answers with an ``ErrorResponse``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from tango_core.core.errors import TangoError
from tango_core.external.loop_messages import LoopGeometry
from tango_core.external.model_wrapper import TrialMode

from tango_universal_connector.errors import error_kind
from tango_universal_connector.sessions import ModelFactory, ProtocolViolationError, SessionRegistry
from tango_universal_connector.timing import SERVER_TIMING_HEADER, server_timing_value
from tango_universal_connector.wire import (
    CONTRACT,
    CONTRACT_VERSION,
    CommitRequest,
    ErrorBody,
    ErrorKind,
    ErrorResponse,
    ServiceInfo,
    SessionCreated,
    SessionStatus,
    TrialRequest,
    TrialResponse,
)

logger = logging.getLogger(__name__)

HTTP_BAD_REQUEST = 400
HTTP_UNPROCESSABLE = 422
HTTP_INTERNAL_ERROR = 500

ERROR_ANSWERS: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorResponse, "description": "The request does not match the API (protocol)."},
    404: {"model": ErrorResponse, "description": "There is no such session (protocol)."},
    409: {"model": ErrorResponse, "description": "The request is out of order for the session (protocol)."},
    422: {"model": ErrorResponse, "description": "The model failed: configuration, convergence or physics."},
    500: {"model": ErrorResponse, "description": "The server or the model failed outside its physics."},
}
"""The error answers every endpoint documents in the OpenAPI document."""


def error_answer(status_code: int, kind: ErrorKind, message: str) -> JSONResponse:
    """Return an error answer the client maps back to a TANGO error or a boundary error."""
    body = ErrorResponse(error=ErrorBody(kind=kind, message=message))
    return JSONResponse(status_code=status_code, content=body.model_dump(mode="json"))


def validation_message(error: RequestValidationError) -> str:
    """Return the fields that failed validation and why, in one line."""
    problems = (
        f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}" for problem in error.errors()
    )
    return f"The request does not match the API: {'; '.join(problems)}."


def add_error_answers(app: FastAPI) -> None:
    """Answer every error with an ``ErrorResponse`` of the matching kind."""

    @app.exception_handler(ProtocolViolationError)
    def protocol_violation(request: Request, error: ProtocolViolationError) -> JSONResponse:
        """Answer a request that breaks the API with its status: unknown session, or out of order."""
        del request
        return error_answer(error.status_code, ErrorKind.PROTOCOL, str(error))

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        """Answer a body that fails TANGO's message validation with 400, naming each field."""
        del request
        return error_answer(HTTP_BAD_REQUEST, ErrorKind.PROTOCOL, validation_message(error))

    @app.exception_handler(TangoError)
    def model_failure(request: Request, error: TangoError) -> JSONResponse:
        """Answer a TANGO error the model raised with 422 and its kind; the client raises the same error."""
        del request
        return error_answer(HTTP_UNPROCESSABLE, error_kind(error), str(error))

    @app.exception_handler(Exception)
    def unexpected_failure(request: Request, error: Exception) -> JSONResponse:
        """Log any other failure in full and answer 500 with its type only."""
        logger.error("%s %s failed unexpectedly.", request.method, request.url.path, exc_info=error)
        return error_answer(
            HTTP_INTERNAL_ERROR,
            ErrorKind.INFRASTRUCTURE,
            f"The model failed outside its physics ({type(error).__name__}); "
            "the server's log has the details.",
        )


def create_app(model_factory: ModelFactory, model_name: str) -> FastAPI:
    """Return a server that gives each new session a model built by ``model_factory``.

    Args:
        model_factory: Builds one in-process ``ModelBackend`` of the loop per session.
        model_name: The model's name, reported by ``GET /v1/info``.
    """
    sessions = SessionRegistry(model_factory)
    info = ServiceInfo(
        contract=CONTRACT,
        contract_version=CONTRACT_VERSION,
        model=model_name,
        # Version 1 of the contract carries only models whose trials repeat from the committed state.
        trial_mode=TrialMode.REPEATABLE,
    )
    app = FastAPI(
        title=f"TANGO {CONTRACT} model: {model_name}",
        version=CONTRACT_VERSION,
        separate_input_output_schemas=False,
        responses=ERROR_ANSWERS,
    )
    add_error_answers(app)

    @app.middleware("http")
    async def time_each_request(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Tell the client how long the server spent on the request, in the Server-Timing header."""
        begun = time.perf_counter()
        response = await call_next(request)
        response.headers[SERVER_TIMING_HEADER] = server_timing_value(time.perf_counter() - begun)
        return response

    @app.get("/v1/info")
    def service_info() -> ServiceInfo:
        """Name the contract, its version, and the model behind this server."""
        return info

    @app.post("/v1/sessions", status_code=201)
    def create_session(setup: LoopGeometry) -> SessionCreated:
        """Open a session for the loop's geometry and report the model's effective settings."""
        return sessions.create(setup)

    @app.post("/v1/sessions/{session_id}/trial")
    def run_trial(session_id: str, request: TrialRequest) -> TrialResponse:
        """Run one trial from the committed state; the model starts on the session's first trial."""
        return sessions.trial(session_id, request)

    @app.post("/v1/sessions/{session_id}/commit")
    def commit_trial(session_id: str, request: CommitRequest) -> SessionStatus:
        """Commit the pending trial; the commit of the last committed trial again changes nothing."""
        return sessions.commit(session_id, request.trial_id)

    @app.get("/v1/sessions/{session_id}/diagnostics")
    def trial_diagnostics(session_id: str) -> dict[str, Any]:
        """Report the model's own diagnostics of the pending trial; their content is the model's."""
        return sessions.diagnostics(session_id)

    @app.get("/v1/sessions/{session_id}/status")
    def session_status(session_id: str) -> SessionStatus:
        """Report where the session stands, for example after a commit whose answer was lost."""
        return sessions.status(session_id)

    @app.delete("/v1/sessions/{session_id}", status_code=204)
    def delete_session(session_id: str) -> Response:
        """Release the session, with its model and run directory; an unknown session changes nothing."""
        sessions.delete(session_id)
        return Response(status_code=204)

    return app
