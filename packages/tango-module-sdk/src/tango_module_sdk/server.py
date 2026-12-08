# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The SDK's server: an in-process model of one contract, served over the REST API.

The request and answer bodies are the contract's messages inside the envelope of
``contract.envelope``, so the OpenAPI document FastAPI generates (``/openapi.json``, ``/docs``)
describes the contract's own message models, field docstrings included. A repeatable model
answers trials and commits; a stateless one answers evaluations. Every error answers with an
``ErrorResponse``. Nothing here imports tango-core: a server for TANGO's own backends passes
``tango_universal_connector.errors.tango_error_kind`` as ``classify_error``.
"""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from tango_module_sdk.contract.envelope import (
    CommitRequest,
    ContractSpec,
    ErrorBody,
    ErrorKind,
    ErrorResponse,
    EvaluateRequest,
    EvaluateResponse,
    ModelError,
    ServiceInfo,
    SessionCreated,
    SessionStatus,
    TrialMode,
    TrialRequest,
    TrialResponse,
)
from tango_module_sdk.contract.routes import (
    COMMIT,
    CREATE_SESSION,
    DELETE_SESSION,
    DIAGNOSTICS,
    EVALUATE,
    INFO,
    STATUS,
    TRIAL,
    Route,
)
from tango_module_sdk.sessions import ModelFactory, ProtocolViolationError, SessionRegistry
from tango_module_sdk.timing import SERVER_TIMING_HEADER, server_timing_value

logger = logging.getLogger(__name__)

ERROR_ANSWERS: dict[int | str, dict[str, Any]] = {
    HTTPStatus.BAD_REQUEST: {
        "model": ErrorResponse,
        "description": "The request does not match the API (protocol).",
    },
    HTTPStatus.NOT_FOUND: {"model": ErrorResponse, "description": "There is no such session (protocol)."},
    HTTPStatus.CONFLICT: {
        "model": ErrorResponse,
        "description": "The request is out of order for the session (protocol).",
    },
    HTTPStatus.UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": "The model failed: configuration, convergence or physics.",
    },
    HTTPStatus.INTERNAL_SERVER_ERROR: {
        "model": ErrorResponse,
        "description": "The server or the model failed outside its physics.",
    },
}
"""The error answers every endpoint documents in the OpenAPI document."""

ErrorClassifier = Callable[[Exception], ErrorKind | None]
"""Names the kind of a model's exception the kit does not know, or ``None`` for an unexpected one."""


def error_answer(status_code: HTTPStatus, kind: ErrorKind, message: str) -> JSONResponse:
    """Return an error answer the client maps back to a TANGO error or a boundary error."""
    body = ErrorResponse(error=ErrorBody(kind=kind, message=message))
    return JSONResponse(status_code=status_code, content=body.model_dump(mode="json"))


def validation_message(error: RequestValidationError) -> str:
    """Return the fields that failed validation and why, in one line."""
    problems = (
        f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}" for problem in error.errors()
    )
    return f"The request does not match the API: {'; '.join(problems)}."


def add_error_answers(app: FastAPI, classify_error: ErrorClassifier | None) -> None:
    """Answer every error with an ``ErrorResponse`` of the matching kind."""

    @app.exception_handler(ProtocolViolationError)
    def protocol_violation(request: Request, error: ProtocolViolationError) -> JSONResponse:
        """Answer a request that breaks the API with its status: unknown session, or out of order."""
        del request
        return error_answer(error.status_code, ErrorKind.PROTOCOL, str(error))

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        """Answer a body that fails the contract's message validation with 400, naming each field."""
        del request
        return error_answer(HTTPStatus.BAD_REQUEST, ErrorKind.PROTOCOL, validation_message(error))

    @app.exception_handler(Exception)
    def model_or_unexpected_failure(request: Request, error: Exception) -> JSONResponse:
        """Answer a model's failure with 422 and its kind; log any other failure and answer 500."""
        kind = error.kind if isinstance(error, ModelError) else None
        if kind is None and classify_error is not None:
            kind = classify_error(error)
        if kind is not None:
            return error_answer(HTTPStatus.UNPROCESSABLE_ENTITY, kind, str(error))
        logger.error("%s %s failed unexpectedly.", request.method, request.url.path, exc_info=error)
        return error_answer(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            ErrorKind.INFRASTRUCTURE,
            f"The model failed outside its physics ({type(error).__name__}); "
            "the server's log has the details.",
        )


def add_route(
    app: FastAPI,
    route: Route,
    endpoint: Callable[..., Any],
    status_code: HTTPStatus = HTTPStatus.OK,
) -> None:
    """Serve ``route`` with ``endpoint``, which answers with ``status_code`` when it succeeds."""
    app.add_api_route(route.path, endpoint, methods=[route.method], status_code=status_code)


def typed(function: Callable[..., Any], returns: object, **parameters: object) -> Callable[..., Any]:
    """Give ``function`` the contract's message types, which FastAPI reads for validation and the schema.

    The route functions are written once for every contract; their body and answer types are
    the contract's, known only when the app is built.
    """
    signature = inspect.signature(function)
    replaced = [
        p.replace(annotation=parameters.get(p.name, p.annotation)) for p in signature.parameters.values()
    ]
    # inspect.signature, and so FastAPI, reads __signature__ from the function's attributes.
    vars(function)["__signature__"] = signature.replace(parameters=replaced, return_annotation=returns)
    return function


def create_app(
    model_factory: ModelFactory,
    model_name: str,
    contract: ContractSpec,
    classify_error: ErrorClassifier | None = None,
) -> FastAPI:
    """Return a server that gives each new session a model of ``contract`` built by ``model_factory``.

    Args:
        model_factory: Builds one in-process model per session: a repeatable one (TANGO's
            ``ModelBackend``) or a stateless one, as ``contract.trial_mode`` says.
        model_name: The model's name, reported at the ``INFO`` route.
        contract: The contract's name, version, trial mode and messages.
        classify_error: Names the kind of exceptions the model raises that are not the kit's
            ``ModelError``; a server for TANGO's own backends passes
            ``tango_universal_connector.errors.tango_error_kind``.
    """
    sessions = SessionRegistry(model_factory, contract)
    info = ServiceInfo(
        contract=contract.name,
        contract_version=contract.version,
        model=model_name,
        trial_mode=contract.trial_mode,
    )
    app = FastAPI(
        title=f"TANGO {contract.name} model: {model_name}",
        version=contract.version,
        separate_input_output_schemas=False,
        responses=ERROR_ANSWERS,
    )
    add_error_answers(app, classify_error)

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

    def service_info() -> ServiceInfo:
        """Name the contract, its version, and the model behind this server."""
        return info

    add_route(app, INFO, service_info)

    def create_session(setup: Any) -> Any:
        """Open a session and report the model's effective settings; nothing is started."""
        return sessions.create(setup)

    add_route(
        app,
        CREATE_SESSION,
        typed(create_session, SessionCreated[contract.settings], setup=contract.setup),  # type: ignore[name-defined]  # ty: ignore[invalid-type-form]
        HTTPStatus.CREATED,
    )

    if contract.trial_mode is TrialMode.REPEATABLE:
        add_trial_routes(app, sessions, contract)
    elif contract.trial_mode is TrialMode.STATELESS:

        def evaluate(session_id: str, request: Any) -> Any:
            """Evaluate the inputs with the session's model; the same request always gets the same answer."""
            return sessions.evaluate(session_id, request)

        add_route(
            app,
            EVALUATE,
            typed(evaluate, EvaluateResponse[contract.result], request=EvaluateRequest[contract.inputs]),  # type: ignore[name-defined]  # ty: ignore[invalid-type-form]
        )
    else:
        raise ValueError(f"The module SDK does not serve {contract.trial_mode} models yet.")

    def delete_session(session_id: str) -> Response:
        """Release the session, with its model and run directory; an unknown session changes nothing."""
        sessions.delete(session_id)
        return Response(status_code=HTTPStatus.NO_CONTENT)

    add_route(app, DELETE_SESSION, delete_session, HTTPStatus.NO_CONTENT)
    return app


def add_trial_routes(app: FastAPI, sessions: SessionRegistry, contract: ContractSpec) -> None:
    """Add a repeatable model's routes: trials, commits, the model's diagnostics, and a session's status."""

    def run_trial(session_id: str, request: Any) -> Any:
        """Run one trial from the committed state; the model starts on the session's first trial."""
        return sessions.trial(session_id, request)

    add_route(
        app,
        TRIAL,
        typed(run_trial, TrialResponse[contract.result], request=TrialRequest[contract.inputs]),  # type: ignore[name-defined]  # ty: ignore[invalid-type-form]
    )

    def commit_trial(session_id: str, request: CommitRequest) -> SessionStatus:
        """Commit the pending trial; the commit of the last committed trial again changes nothing."""
        return sessions.commit(session_id, request.trial_id)

    def trial_diagnostics(session_id: str) -> dict[str, Any]:
        """Report the model's own diagnostics of the pending trial; their content is the model's."""
        return sessions.diagnostics(session_id)

    def session_status(session_id: str) -> SessionStatus:
        """Report where the session stands, for example after a commit whose answer was lost."""
        return sessions.status(session_id)

    add_route(app, COMMIT, commit_trial)
    add_route(app, DIAGNOSTICS, trial_diagnostics)
    add_route(app, STATUS, session_status)
