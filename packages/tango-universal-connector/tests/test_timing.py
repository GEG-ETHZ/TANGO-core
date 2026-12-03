# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How long each call takes, and how much of it the server spends: the Server-Timing header and its use."""

from __future__ import annotations

import gc
import json
import re
from pathlib import Path

import pytest
from external_model_examples import ONE_YEAR, example_geometry, example_trial_inputs
from served import ServedStandIn

from tango_universal_connector.client import HttpBackend
from tango_universal_connector.timing import TIMINGS_FILE_ENV, CallTimings, server_seconds

TRIAL_ROUTE = "POST /v1/sessions/{session_id}/trial"
COMMIT_ROUTE = "POST /v1/sessions/{session_id}/commit"


def started_backend(served: ServedStandIn, tmp_path: Path) -> HttpBackend:
    """Return an HTTP backend with a session for the example loop, ready for its first trial."""
    backend = served.backend()
    backend.describe(example_geometry())
    backend.start(tmp_path, None)
    return backend


def test_every_answer_says_how_long_the_server_took(served_stand_in: ServedStandIn) -> None:
    """The server answers with the standard Server-Timing header, in milliseconds."""
    answer = served_stand_in.client().get("/v1/info")

    assert re.fullmatch(r"app;dur=\d+\.\d{3}", answer.headers["Server-Timing"])


def test_an_error_answer_says_how_long_the_server_took(served_stand_in: ServedStandIn) -> None:
    """Refused requests are timed too, so every round trip has its server part."""
    answer = served_stand_in.client().get("/v1/sessions/unknown/status")

    assert answer.status_code == 404
    assert "app;dur=" in answer.headers["Server-Timing"]


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        ("app;dur=12.5", 0.0125),
        ("db;dur=3, app;dur=7", 0.007),
        ('app;desc="server";dur=2', 0.002),
        (None, None),
        ("db;dur=3", None),
        ("app;dur=soon", None),
    ],
)
def test_the_server_part_is_read_from_the_header(header: str | None, seconds: float | None) -> None:
    """Only a well-formed ``app`` metric counts; anything else is unknown, never zero."""
    assert server_seconds(header) == (None if seconds is None else pytest.approx(seconds))


def test_the_backend_times_every_call_and_the_server_part_of_it(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
) -> None:
    """Each route's calls, round trip and server time add up; the server part never exceeds the round trip."""
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    backend.commit()

    timings = backend.timings

    assert {"GET /v1/info", "POST /v1/sessions", TRIAL_ROUTE, COMMIT_ROUTE} <= set(timings)
    trials = timings[TRIAL_ROUTE]
    assert trials.calls == 2
    assert trials.calls_without_server_time == 0
    assert 0.0 < trials.server_seconds <= trials.round_trip_seconds
    assert trials.between_processes_seconds == pytest.approx(
        trials.round_trip_seconds - trials.server_seconds,
    )


def test_call_timings_add_up_without_changing_the_original() -> None:
    """Adding a call returns new timings; a call without a server time is counted apart."""
    empty = CallTimings()
    one = empty.plus(round_trip_seconds=0.5, server_seconds=0.4)
    two = one.plus(round_trip_seconds=0.25, server_seconds=None)

    assert empty == CallTimings()
    assert (two.calls, two.calls_without_server_time) == (2, 1)
    assert two.round_trip_seconds == pytest.approx(0.75)
    assert two.server_seconds == pytest.approx(0.4)


def test_a_released_backend_appends_its_timings_to_the_file_named_in_the_environment(
    served_stand_in: ServedStandIn,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A TANGO run in another process hands its timings over this way, one JSON line per backend."""
    timings_file = tmp_path / "timings.jsonl"
    monkeypatch.setenv(TIMINGS_FILE_ENV, str(timings_file))
    backend = started_backend(served_stand_in, tmp_path)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    del backend
    gc.collect()

    (line,) = timings_file.read_text(encoding="utf-8").splitlines()
    routes = json.loads(line)["routes"]
    assert routes[TRIAL_ROUTE]["calls"] == 1
    assert routes[TRIAL_ROUTE]["server_seconds"] <= routes[TRIAL_ROUTE]["round_trip_seconds"]
