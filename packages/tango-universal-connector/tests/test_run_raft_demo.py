# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The demo runner's handling of the processes it starts."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from live_server import serving
from processes import run_timed, started
from run_raft_demo import serving_raft
from served import ServedStandIn

SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]
"""A process that would run for a minute if nothing stopped it."""


def test_a_process_the_demo_started_is_stopped_when_the_demo_fails(tmp_path: Path) -> None:
    """However the demo ends, nothing it started keeps running."""
    with (
        pytest.raises(RuntimeError, match="a run failed"),
        started(SLEEPER, tmp_path / "sleeper.log") as process,
    ):
        raise RuntimeError("a run failed")

    assert process.poll() is not None


def test_a_run_that_fails_names_its_exit_code_and_its_log(tmp_path: Path) -> None:
    """A failed run is an error that says where to look."""
    log = tmp_path / "failing.log"

    with pytest.raises(RuntimeError, match=r"code 3.*failing\.log"):
        run_timed([sys.executable, "-c", "import sys; sys.exit(3)"], log, cwd=tmp_path)


def test_a_run_reports_its_wall_time(tmp_path: Path) -> None:
    """A run that succeeds returns how long it took."""
    seconds = run_timed([sys.executable, "-c", "pass"], tmp_path / "ok.log", cwd=tmp_path)

    assert 0.0 < seconds < 60.0


def test_a_port_already_in_use_is_refused_before_a_server_starts(
    tmp_path: Path,
    served_stand_in: ServedStandIn,
) -> None:
    """The demo never takes a server that was already running for the one it starts."""
    log = tmp_path / "raft_server.log"
    with serving(served_stand_in.app) as url:
        port = int(url.rsplit(":", 1)[1])

        with pytest.raises(RuntimeError, match=f"{port} is already in use"), serving_raft(port, log):
            pass

    assert not log.exists(), "no server was started"
