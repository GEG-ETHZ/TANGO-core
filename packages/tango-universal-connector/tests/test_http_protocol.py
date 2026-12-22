# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""What only a process boundary needs: the API's description, sessions, trial ids, and its errors.

TANGO's own tests (``test_http_conformance``, ``test_http_lifecycle``) cover the loop's
contract over HTTP. These cover what has no in-process counterpart.
"""

from __future__ import annotations

import gc
import logging
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path

import httpx
import pytest
from external_model_examples import ONE_YEAR, example_settings, example_setup, example_trial_inputs
from fastapi.testclient import TestClient
from served import STAND_IN_NAME, ServedStandIn

from tango_core.core.errors import ComponentSolveError, ConfigError, TangoError
from tango_module_sdk.contract.envelope import ErrorKind
from tango_module_sdk.contract.routes import COMMIT, DELETE_SESSION, INFO, STATUS, TRIAL
from tango_module_sdk.contract.subsurface_loop import (
    SUBSURFACE_LOOP,
    InjectionWellheadInputs,
    LoopTrialDiagnostics,
)
from tango_universal_connector.client import HttpBackend
from tango_universal_connector.errors import ExternalExecutionError, ExternalProtocolError

SERVER_URL = "http://testserver"
"""The base URL TestClient answers on."""


def started_backend(served: ServedStandIn, tmp_path: Path) -> HttpBackend:
    """Return an HTTP backend with a session for the example loop, ready for its first trial."""
    backend = served.backend()
    backend.describe(example_setup())
    backend.start(tmp_path, None)
    return backend


def forwarding_client(
    server: TestClient,
    handle_commit: Callable[[httpx.Request], httpx.Response],
) -> httpx.Client:
    """Return a client that sends commits to ``handle_commit`` and every other request to ``server``."""

    def forward(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commit"):
            return handle_commit(request)
        answer = server.send(request)
        return httpx.Response(answer.status_code, headers=answer.headers, content=answer.content)

    return httpx.Client(transport=httpx.MockTransport(forward), base_url=SERVER_URL)


def test_the_api_description_is_built_from_tangos_message_models(served_stand_in: ServedStandIn) -> None:
    """The OpenAPI document names TANGO's loop messages and carries their field docstrings."""
    schemas = served_stand_in.client().get("/openapi.json").json()["components"]["schemas"]

    for name in (
        "LoopSetup",
        "LoopGeometry",
        "LoopSettings",
        "LoopTrialInputs",
        "LoopTrialResult",
        "ErrorResponse",
    ):
        assert name in schemas, name
    assert set(schemas["LoopTrialInputs"]["properties"]) == {"injection_wellhead", "production_wellhead"}
    mass_rate = schemas["InjectionWellheadInputs"]["properties"]["mass_rate"]
    assert mass_rate["description"] == InjectionWellheadInputs.model_fields["mass_rate"].description


def test_the_server_reports_the_contract_and_the_model(served_stand_in: ServedStandIn) -> None:
    """``GET /v1/info`` names the contract, its version and the model behind it."""
    info = served_stand_in.client().get(INFO.path).json()

    assert info == {
        "contract": SUBSURFACE_LOOP.name,
        "contract_version": str(SUBSURFACE_LOOP.version),
        "model": STAND_IN_NAME,
        "trial_mode": "repeatable",
    }


def test_a_server_for_another_contract_is_refused_with_a_config_error() -> None:
    """A backend pointed at a server of another contract refuses it before opening a session."""
    sessions_opened: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == INFO.path:
            other = {
                "contract": "surface-plant",
                "contract_version": "1.0",
                "model": "my plant",
                "trial_mode": "repeatable",
            }
            return httpx.Response(200, json=other)
        sessions_opened.append(request)
        return httpx.Response(500)

    backend = HttpBackend(httpx.Client(transport=httpx.MockTransport(answer), base_url=SERVER_URL))
    with pytest.raises(ConfigError, match="surface-plant"):
        backend.describe(example_setup())
    assert sessions_opened == []


@pytest.mark.parametrize(
    ("served", "advice"),
    [
        (f"{SUBSURFACE_LOOP.version.major}.{SUBSURFACE_LOOP.version.minor + 1}", "newer"),
        (f"{SUBSURFACE_LOOP.version.major + 1}.0", "another major"),
    ],
)
def test_a_server_of_a_newer_minor_or_another_major_is_refused(served: str, advice: str) -> None:
    """A newer minor may answer fields this client does not know, and another major anything else."""
    sessions_opened: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == INFO.path:
            info = {
                "contract": SUBSURFACE_LOOP.name,
                "contract_version": served,
                "model": "RAFT",
                "trial_mode": "repeatable",
            }
            return httpx.Response(200, json=info)
        sessions_opened.append(request)
        return httpx.Response(500)

    backend = HttpBackend(httpx.Client(transport=httpx.MockTransport(answer), base_url=SERVER_URL))
    with pytest.raises(ConfigError, match=advice):
        backend.describe(example_setup())
    assert sessions_opened == []


def test_a_repeated_commit_of_the_committed_trial_changes_nothing(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """A commit sent again, as after a lost answer, gets the session's status back and commits nothing."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    backend.commit()
    rock_temperature = served_stand_in.models[0].rock_temperature

    again = served_stand_in.client().post(COMMIT.path_for(backend.session_id), json={"trial_id": 1})

    assert again.status_code == HTTPStatus.OK
    assert again.json()["committed_time"] == pytest.approx(ONE_YEAR)
    assert served_stand_in.models[0].committed_time == pytest.approx(ONE_YEAR)
    assert served_stand_in.models[0].rock_temperature == rock_temperature


def test_a_commit_of_a_trial_that_is_not_pending_is_a_protocol_error(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """Only the last successful trial can be committed; any other trial id is refused."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    refused = served_stand_in.client().post(COMMIT.path_for(backend.session_id), json={"trial_id": 7})

    assert refused.status_code == HTTPStatus.CONFLICT
    assert refused.json()["error"]["kind"] == ErrorKind.PROTOCOL
    assert served_stand_in.models[0].committed_time == 0.0


def test_a_trial_that_does_not_start_at_the_committed_time_never_reaches_the_model(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """The server refuses a trial from another time with a protocol error, before the model runs."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    with pytest.raises(ExternalProtocolError, match="committed time"):
        backend.trial(ONE_YEAR, 2 * ONE_YEAR, example_trial_inputs())
    assert served_stand_in.models[0].trial_starts == [0.0]


def test_an_unknown_session_is_a_protocol_error(served_stand_in: ServedStandIn) -> None:
    """A request for a session the server does not hold is answered with 404 and a protocol error."""
    answer = served_stand_in.client().get(STATUS.path_for("no-such-session"))

    assert answer.status_code == HTTPStatus.NOT_FOUND
    assert answer.json()["error"]["kind"] == ErrorKind.PROTOCOL


def test_a_request_that_breaks_the_message_rules_is_a_protocol_error(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """A negative injection temperature fails TANGO's message validation on the server, naming the field."""
    backend = started_backend(served_stand_in, tmp_path)
    inputs = example_trial_inputs().model_dump(mode="json")
    inputs["injection_wellhead"]["temperature"] = -1.0
    request = {"trial_id": 1, "t_start": 0.0, "t_end": ONE_YEAR, "inputs": inputs}

    answer = served_stand_in.client().post(TRIAL.path_for(backend.session_id), json=request)

    assert answer.status_code == HTTPStatus.BAD_REQUEST
    assert answer.json()["error"]["kind"] == ErrorKind.PROTOCOL
    assert "temperature" in answer.json()["error"]["message"]
    assert served_stand_in.models[0].trial_starts == []


def test_a_model_failure_outside_tangos_errors_is_an_execution_error(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """An unexpected exception in the served model reaches TANGO as an execution error, not a TANGO error."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    def crash(t_start: float, t_end: float, inputs: object) -> None:
        raise KeyError(f"lost track of the mesh between {t_start} and {t_end} for {inputs}")

    served_stand_in.models[0].trial = crash  # type: ignore[method-assign,assignment]

    with pytest.raises(ExternalExecutionError, match="KeyError") as raised:
        backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    assert not isinstance(raised.value, TangoError)
    # The details stay in the server's log; the answer names only the type of failure.
    assert "lost track" not in str(raised.value)
    assert backend.status().pending_trial_id is None


def test_a_physical_failure_of_the_model_arrives_as_a_tango_error(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """Any other TANGO error of the model arrives as ``ComponentSolveError``, with its message intact."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    def boil(t_start: float, t_end: float, inputs: object) -> None:
        del t_start, t_end, inputs
        raise TangoError("The production well boils at 1200 m.")

    served_stand_in.models[0].trial = boil  # type: ignore[method-assign,assignment]

    with pytest.raises(ComponentSolveError, match="boils at 1200 m"):
        backend.trial(0.0, ONE_YEAR, example_trial_inputs())


def test_an_unreachable_server_is_an_execution_error_not_a_tango_error() -> None:
    """A server that cannot be reached is not a failed design: the error is not a ``TangoError``."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    backend = HttpBackend(httpx.Client(transport=httpx.MockTransport(refuse), base_url=SERVER_URL))
    with pytest.raises(ExternalExecutionError, match="Connection refused") as raised:
        backend.describe(example_setup())
    assert not isinstance(raised.value, TangoError)


def test_a_commit_whose_response_was_lost_is_resolved_through_the_status(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """The commit reached the model but its answer timed out: the status shows it kept; the run goes on."""
    server = served_stand_in.client()

    def commit_then_time_out(request: httpx.Request) -> httpx.Response:
        server.send(request)
        raise httpx.ReadTimeout("The commit's response did not arrive.", request=request)

    backend = HttpBackend(forwarding_client(server, commit_then_time_out))
    backend.describe(example_setup())
    backend.start(tmp_path, None)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    backend.commit()

    assert backend.status().committed_time == pytest.approx(ONE_YEAR)
    backend.trial(ONE_YEAR, 2 * ONE_YEAR, example_trial_inputs())
    assert served_stand_in.models[0].trial_starts == pytest.approx([0.0, ONE_YEAR])


def test_a_commit_that_never_reached_the_model_raises_an_execution_error(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """The commit timed out before the server saw it: the status shows nothing committed, so commit raises."""
    server = served_stand_in.client()

    def time_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("The commit did not reach the server.", request=request)

    backend = HttpBackend(forwarding_client(server, time_out))
    backend.describe(example_setup())
    backend.start(tmp_path, None)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    with pytest.raises(ExternalExecutionError, match="did not reach"):
        backend.commit()
    assert served_stand_in.models[0].committed_time == 0.0


def test_an_output_directory_on_the_client_is_refused(served_stand_in: ServedStandIn, tmp_path: Path) -> None:
    """A model reached over HTTP keeps its files on its server; a local output directory is a config error."""
    backend = served_stand_in.backend()
    backend.describe(example_setup())

    with pytest.raises(ConfigError, match="output"):
        backend.start(tmp_path / "run", tmp_path / "out")


def test_close_releases_the_session(served_stand_in: ServedStandIn, tmp_path: Path) -> None:
    """After ``close``, the server no longer holds the session."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    session_id = backend.session_id

    backend.close()

    assert backend.session_id is None
    assert served_stand_in.client().get(STATUS.path_for(session_id)).status_code == HTTPStatus.NOT_FOUND


def test_describe_opens_a_new_session_after_the_server_forgot_the_old_one(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """A server that lost the session, after a restart for example, does not block the next describe."""
    backend = started_backend(served_stand_in, tmp_path)
    forgotten = backend.session_id
    served_stand_in.client().delete(DELETE_SESSION.path_for(forgotten))

    backend.describe(example_setup())

    assert backend.session_id not in (None, forgotten)
    assert not backend.status().started


def test_a_failed_start_leaves_the_session_unstarted_and_removes_its_run_directory(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """A model that cannot start fails the first trial with its own error and leaves nothing behind."""
    backend = started_backend(served_stand_in, tmp_path)
    run_dirs: list[Path] = []

    def refuse_to_start(run_dir: Path, output_dir: Path | None) -> None:
        del output_dir
        run_dirs.append(run_dir)
        raise ConfigError("The mesh file is missing.")

    served_stand_in.models[0].start = refuse_to_start  # type: ignore[method-assign]

    with pytest.raises(ConfigError, match="mesh file"):
        backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    assert not backend.status().started
    assert len(run_dirs) == 1
    assert not run_dirs[0].exists()


def test_a_trial_id_that_was_already_used_is_a_protocol_error(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """Trial ids must increase within a session, so a commit can never name two different trials."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    inputs = example_trial_inputs().model_dump(mode="json")
    request = {"trial_id": 1, "t_start": 0.0, "t_end": ONE_YEAR, "inputs": inputs}

    answer = served_stand_in.client().post(TRIAL.path_for(backend.session_id), json=request)

    assert answer.status_code == HTTPStatus.CONFLICT
    assert answer.json()["error"]["kind"] == ErrorKind.PROTOCOL
    assert served_stand_in.models[0].trial_starts == [0.0]


def test_the_model_runs_from_the_committed_time_not_the_requested_one(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """A start time within tolerance of the committed time is accepted; the model gets the committed time."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    backend.commit()
    model = served_stand_in.models[0]

    backend.trial(ONE_YEAR * (1.0 + 1e-13), 2 * ONE_YEAR, example_trial_inputs())

    # The same float handed through, not a computed one: exact equality is the check.
    assert model.trial_starts[-1] == model.committed_time


def test_an_answer_that_cannot_be_decoded_is_an_execution_error() -> None:
    """An answer whose body cannot be decoded is a failure of the boundary, raised as an execution error."""

    def garbled(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"not gzip")

    backend = HttpBackend(httpx.Client(transport=httpx.MockTransport(garbled), base_url=SERVER_URL))
    with pytest.raises(ExternalExecutionError, match="DecodingError"):
        backend.describe(example_setup())


def test_a_model_that_reports_no_diagnostics_answers_empty_ones(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """Both parts of the diagnostics are optional; the stand-in loop reports neither."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    assert backend.diagnostics() == LoopTrialDiagnostics()


def test_a_backend_that_goes_away_releases_its_session(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """When nothing refers to a backend any more, as when a TANGO run ends, its session is released."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    session_id = backend.session_id

    del backend
    gc.collect()

    assert served_stand_in.client().get(STATUS.path_for(session_id)).status_code == HTTPStatus.NOT_FOUND


def test_close_is_safe_without_a_session_and_twice(served_stand_in: ServedStandIn) -> None:
    """Closing never raises for a session that is not there, so it can sit in a finally block."""
    backend = served_stand_in.backend()
    backend.close()
    backend.describe(example_setup())

    backend.close()
    backend.close()

    assert backend.session_id is None


def test_a_release_the_server_cannot_answer_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    """Releasing is best effort: it also runs when the process exits, where an exception has nowhere to go."""
    info = {
        "contract": SUBSURFACE_LOOP.name,
        "contract_version": str(SUBSURFACE_LOOP.version),
        "model": "RAFT",
        "trial_mode": "repeatable",
    }
    created = {"session_id": "s1", "settings": example_settings().model_dump(mode="json")}

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            raise httpx.ConnectError("Connection refused", request=request)
        if request.url.path == INFO.path:
            return httpx.Response(200, json=info)
        return httpx.Response(201, json=created)

    backend = HttpBackend(httpx.Client(transport=httpx.MockTransport(answer), base_url=SERVER_URL))
    backend.describe(example_setup())

    with caplog.at_level(logging.WARNING):
        backend.close()

    assert backend.session_id is None
    assert "could not release session s1" in caplog.text.lower()
