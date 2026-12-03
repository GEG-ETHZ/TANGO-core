# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The demo's breakdown of a run's time into TANGO's process, between the processes, and RAFT."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from run_raft_demo import run_timed
from time_breakdown import breakdown_in_process, breakdown_over_http, markdown

TRIAL = "POST /v1/sessions/{session_id}/trial"
COMMIT = "POST /v1/sessions/{session_id}/commit"


def timings_line(routes: dict[str, tuple[int, float, float]]) -> str:
    """Return one backend's timings as the client writes them: calls, round trip and server time per route."""
    return json.dumps(
        {
            "routes": {
                route: {
                    "calls": calls,
                    "round_trip_seconds": round_trip,
                    "server_seconds": server,
                    "calls_without_server_time": 0,
                }
                for route, (calls, round_trip, server) in routes.items()
            },
        },
    )


def test_a_run_over_http_splits_into_tango_between_and_the_server() -> None:
    """TANGO's share is the time not spent waiting; the round trips split into server and in between."""
    lines = [timings_line({TRIAL: (11, 250.0, 248.5), COMMIT: (3, 0.6, 0.3)})]

    split = breakdown_over_http(wall_seconds=300.0, timings_lines=lines)

    assert split.raft_seconds == pytest.approx(248.8)
    assert split.between_processes_seconds is not None
    assert split.between_processes_seconds == pytest.approx(250.6 - 248.8)
    assert split.tango_seconds == pytest.approx(300.0 - 250.6)
    assert split.calls == 14
    assert split.tango_seconds + split.between_processes_seconds + split.raft_seconds == pytest.approx(300.0)


def test_timings_of_several_backends_add_up() -> None:
    """One line per released backend; a run that opened two adds both."""
    lines = [timings_line({TRIAL: (2, 10.0, 9.0)}), timings_line({TRIAL: (1, 5.0, 4.5)})]

    split = breakdown_over_http(wall_seconds=20.0, timings_lines=lines)

    assert split.calls == 3
    assert split.raft_seconds == pytest.approx(13.5)


def test_a_run_in_process_has_nothing_between_the_processes() -> None:
    """In process, RAFT's share is TANGO's own solve_seconds, and nothing crosses between processes."""
    split = breakdown_in_process(wall_seconds=290.0, solve_seconds=[100.0, 90.0, 60.5])

    assert split.raft_seconds == pytest.approx(250.5)
    assert split.between_processes_seconds is None
    assert split.tango_seconds == pytest.approx(39.5)


def test_the_markdown_names_each_run_and_each_share() -> None:
    """The summary table lists both runs with their total, TANGO, between and RAFT seconds."""
    table = markdown(
        {
            "in_process": breakdown_in_process(290.0, [250.5]),
            "over_http": breakdown_over_http(300.0, [timings_line({TRIAL: (11, 250.0, 248.5)})]),
        },
    )

    assert "| in_process | 290.0 | 39.5 | none | 250.5 |" in table
    assert "| over_http | 300.0 | 50.0 | 1.5 | 248.5 |" in table


def test_a_run_gets_the_environment_it_is_given(tmp_path: Path) -> None:
    """The over-HTTP run learns where to write its timings through its environment."""
    command = [
        sys.executable,
        "-c",
        "import os, sys; sys.exit(0 if os.environ.get('DEMO_PROBE') == '1' else 4)",
    ]

    assert run_timed(command, tmp_path / "probe.log", cwd=tmp_path, env={"DEMO_PROBE": "1"}) >= 0.0
