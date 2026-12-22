# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The SDK's server: an in-process model of one contract, served over the REST API.

Each contract has its own app function, written with the contract's message types:
``create_surface_plant_app`` for a plant at the surface, which answers evaluations, and
``create_subsurface_loop_app`` for a loop model, which answers trials and commits. FastAPI reads
those types to validate every request and to write the OpenAPI document (``/openapi.json``,
``/docs``), so the document describes the contract's own messages, field docstrings included,
and a type checker checks a module's class against its contract's interface. Every error answers
with an ``ErrorResponse``. Nothing here imports tango-core: a server for TANGO's own backends
passes ``tango_universal_connector.errors.tango_error_kind`` as ``classify_error``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from http import HTTPStatus
from typing import Annotated, Any, NoReturn

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from tango_module_sdk.contract.envelope import (
    CommitRequest,
    ContractSpec,
    ErrorBody,
    ErrorKind,
    ErrorResponse,
    LogLevel,
    ModelError,
    ServiceInfo,
    SessionStatus,
)
from tango_module_sdk.contract.routes import (
    COMMIT,
    CREATE_SESSION,
    DELETE_SESSION,
    DIAGNOSTICS,
    EVALUATE,
    INFO,
    LOG_LEVEL_PARAMETER,
    STATUS,
    TRIAL,
    Route,
)
from tango_module_sdk.contract.subsurface_loop import (
    SUBSURFACE_LOOP,
    LoopSessionCreated,
    LoopSetup,
    LoopTrialDiagnostics,
    LoopTrialRequest,
    LoopTrialResponse,
)
from tango_module_sdk.contract.surface_plant import (
    SURFACE_PLANT,
    PlantEvaluateRequest,
    PlantEvaluateResponse,
    PlantSessionCreated,
    PlantSetup,
)
from tango_module_sdk.modules import SubsurfaceLoopModel, SurfacePlantModel
from tango_module_sdk.sessions import ProtocolViolationError, SessionRegistry
from tango_module_sdk.timing import SERVER_TIMING_HEADER, server_timing_value

logger = logging.getLogger(__name__)

SessionLogLevel = Annotated[
    LogLevel | None,
    Query(
        alias=LOG_LEVEL_PARAMETER,
        description="How much the module logs during this session's calls; without it, the server's own level.",
    ),
]
"""``CREATE_SESSION``'s optional ``LOG_LEVEL_PARAMETER``, as each contract's session route takes it."""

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
"""Names the kind of a model's exception the SDK does not know, or ``None`` for an unexpected one."""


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


def model_title(contract: ContractSpec, model_name: str) -> str:
    """Return the title of a server's OpenAPI document: its contract and the model it serves."""
    return f"TANGO {contract.name} model: {model_name}"


def contract_title(contract: ContractSpec) -> str:
    """Return the title of a contract's published OpenAPI document, which names no model."""
    return f"TANGO {contract.name} contract"


def module_app(
    contract: ContractSpec,
    model_name: str,
    sessions: SessionRegistry,
    classify_error: ErrorClassifier | None,
) -> FastAPI:
    """Return what every contract's server shares: error answers, timing, and the INFO and DELETE_SESSION routes."""
    info = ServiceInfo(
        contract=contract.name,
        contract_version=str(contract.version),
        model=model_name,
        trial_mode=contract.trial_mode,
    )
    app = FastAPI(
        title=model_title(contract, model_name),
        version=str(contract.version),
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

    def delete_session(session_id: str) -> Response:
        """Release the session, with its model and run directory; an unknown session changes nothing."""
        sessions.delete(session_id)
        return Response(status_code=HTTPStatus.NO_CONTENT)

    add_route(app, INFO, service_info)
    add_route(app, DELETE_SESSION, delete_session, HTTPStatus.NO_CONTENT)
    return app


def create_surface_plant_app(
    model_factory: Callable[[], SurfacePlantModel],
    model_name: str,
    classify_error: ErrorClassifier | None = None,
) -> FastAPI:
    """Return a server of the surface-plant contract that gives each new session a model from ``model_factory``.

    Args:
        model_factory: Builds one in-process plant model per session.
        model_name: The model's name, reported at the ``INFO`` route.
        classify_error: Names the kind of exceptions the model raises that are not the SDK's
            ``ModelError``.
    """
    sessions = SessionRegistry(model_factory, SURFACE_PLANT)
    app = module_app(SURFACE_PLANT, model_name, sessions, classify_error)

    def create_session(setup: PlantSetup, log_level: SessionLogLevel = None) -> PlantSessionCreated:
        """Open a session and report the model's effective settings; nothing is started."""
        return PlantSessionCreated.model_validate(sessions.create(setup, log_level), from_attributes=True)

    def evaluate(session_id: str, request: PlantEvaluateRequest) -> PlantEvaluateResponse:
        """Evaluate the inputs with the session's model; the same request always gets the same answer."""
        return PlantEvaluateResponse.model_validate(
            sessions.evaluate(session_id, request),
            from_attributes=True,
        )

    add_route(app, CREATE_SESSION, create_session, HTTPStatus.CREATED)
    add_route(app, EVALUATE, evaluate)
    return app


def create_subsurface_loop_app(
    model_factory: Callable[[], SubsurfaceLoopModel],
    model_name: str,
    classify_error: ErrorClassifier | None = None,
) -> FastAPI:
    """Return a server of the subsurface-loop contract that gives each new session a model from ``model_factory``.

    Args:
        model_factory: Builds one in-process loop model per session (TANGO's ``ModelBackend``).
        model_name: The model's name, reported at the ``INFO`` route.
        classify_error: Names the kind of exceptions the model raises that are not the SDK's
            ``ModelError``; a server for TANGO's own backends passes
            ``tango_universal_connector.errors.tango_error_kind``.
    """
    sessions = SessionRegistry(model_factory, SUBSURFACE_LOOP)
    app = module_app(SUBSURFACE_LOOP, model_name, sessions, classify_error)

    def create_session(setup: LoopSetup, log_level: SessionLogLevel = None) -> LoopSessionCreated:
        """Open a session and report the model's effective settings; nothing is started."""
        return LoopSessionCreated.model_validate(sessions.create(setup, log_level), from_attributes=True)

    def run_trial(session_id: str, request: LoopTrialRequest) -> LoopTrialResponse:
        """Run one trial from the committed state; the model starts on the session's first trial."""
        return LoopTrialResponse.model_validate(sessions.trial(session_id, request), from_attributes=True)

    def trial_diagnostics(session_id: str) -> LoopTrialDiagnostics:
        """Report the model's profile along the well and its own statistics of the pending trial; both optional."""
        reported = sessions.diagnostics(session_id)
        if reported is None:
            return LoopTrialDiagnostics()
        return LoopTrialDiagnostics.model_validate(reported.model_dump())

    add_route(app, CREATE_SESSION, create_session, HTTPStatus.CREATED)
    add_route(app, TRIAL, run_trial)
    add_route(app, DIAGNOSTICS, trial_diagnostics)
    add_commit_routes(app, sessions)
    return app


def add_commit_routes(app: FastAPI, sessions: SessionRegistry) -> None:
    """Add what every repeatable model answers alike: commits and a session's status."""

    def commit_trial(session_id: str, request: CommitRequest) -> SessionStatus:
        """Commit the pending trial; the commit of the last committed trial again changes nothing."""
        return sessions.commit(session_id, request.trial_id)

    def session_status(session_id: str) -> SessionStatus:
        """Report where the session stands, for example after a commit whose answer was lost."""
        return sessions.status(session_id)

    add_route(app, COMMIT, commit_trial)
    add_route(app, STATUS, session_status)


OpenApiDocument = dict[str, Any]
"""An OpenAPI document, as FastAPI writes it and as JSON reads it."""


def no_model() -> NoReturn:
    """Refuse to build a model: a contract's document is written without one.

    Raises:
        RuntimeError: Always.
    """
    raise RuntimeError("A contract's OpenAPI document is written without a model; none is built.")


def contract_document(app: FastAPI, contract: ContractSpec) -> OpenApiDocument:
    """Return ``app``'s OpenAPI document under the title of ``contract``, in place of its model's."""
    document = app.openapi()
    return {**document, "info": {**document["info"], "title": contract_title(contract)}}


def subsurface_loop_document() -> OpenApiDocument:
    """Return the subsurface-loop contract's OpenAPI document: what every loop module's server serves."""
    return contract_document(create_subsurface_loop_app(no_model, model_name=""), SUBSURFACE_LOOP)


def surface_plant_document() -> OpenApiDocument:
    """Return the surface-plant contract's OpenAPI document: what every plant module's server serves."""
    return contract_document(create_surface_plant_app(no_model, model_name=""), SURFACE_PLANT)


@dataclass(frozen=True)
class ContractDocument:
    """One contract's published OpenAPI document: the contract, and how the SDK builds it."""

    contract: ContractSpec
    """The contract the document publishes."""
    build: Callable[[], OpenApiDocument]
    """Build the document from the contract's server."""

    @property
    def file_name(self) -> str:
        """The published file's name: the contract's name, as JSON."""
        return f"{self.contract.name}.json"


CONTRACT_DOCUMENTS = (
    ContractDocument(SUBSURFACE_LOOP, subsurface_loop_document),
    ContractDocument(SURFACE_PLANT, surface_plant_document),
)
"""Each contract's OpenAPI document, which the SDK publishes as a file (``packages/tango-module-sdk/openapi/``)."""
