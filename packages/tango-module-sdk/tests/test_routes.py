# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The REST API's routes: the published methods and paths, and the paths a client requests."""

from __future__ import annotations

import pytest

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


@pytest.mark.parametrize(
    ("route", "label"),
    [
        (INFO, "GET /v1/info"),
        (CREATE_SESSION, "POST /v1/sessions"),
        (DELETE_SESSION, "DELETE /v1/sessions/{session_id}"),
        (TRIAL, "POST /v1/sessions/{session_id}/trial"),
        (COMMIT, "POST /v1/sessions/{session_id}/commit"),
        (DIAGNOSTICS, "GET /v1/sessions/{session_id}/diagnostics"),
        (STATUS, "GET /v1/sessions/{session_id}/status"),
        (EVALUATE, "POST /v1/sessions/{session_id}/evaluate"),
    ],
)
def test_each_route_keeps_its_published_method_and_path(route: Route, label: str) -> None:
    """Every module server and client depends on these: a change here is a new version of the API."""
    assert route.label == label


def test_a_session_route_puts_the_session_id_in_its_path() -> None:
    """A client requests the path of a route inside a session with that session's id."""
    assert TRIAL.path_for("a1b2") == "/v1/sessions/a1b2/trial"


def test_a_route_outside_a_session_keeps_its_path() -> None:
    """A route outside any session is requested at its own path."""
    assert INFO.path_for(None) == "/v1/info"


def test_a_session_route_without_a_session_id_is_refused() -> None:
    """A client that forgets the session id fails before sending anything."""
    with pytest.raises(ValueError, match=r"POST /v1/sessions/\{session_id\}/trial needs a session id"):
        TRIAL.path_for(None)


def test_a_session_id_for_a_route_outside_a_session_is_refused() -> None:
    """A session id given to a route outside any session is a mistake, not ignored."""
    with pytest.raises(ValueError, match="GET /v1/info is not inside a session"):
        INFO.path_for("a1b2")
