# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Where a demo run's time goes: TANGO's process, between the processes, and RAFT.

Over HTTP, the client's timings (``tango_universal_connector.timing``) split each call into the
server's share and the share between the processes; TANGO's share is the rest of the run's
wall time, start-up and writing the results included. In process, RAFT's share is TANGO's own
``solve_seconds``, the wall time of its RAFT trials; RAFT's diagnostics and commits, a small
share, then count as TANGO's.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class TimeBreakdown:
    """One run's wall time, split by where it was spent (s)."""

    wall_seconds: float
    """The whole run, from start to exit."""
    tango_seconds: float
    """In TANGO's process, not waiting for RAFT."""
    between_processes_seconds: float | None
    """Between the processes: the network, HTTP, and JSON outside the server's timer; ``None`` in process."""
    raft_seconds: float
    """On RAFT's side: the server's process over HTTP, RAFT's trials in process."""
    calls: int | None
    """Calls to the server; ``None`` in process."""


def breakdown_over_http(wall_seconds: float, timings_lines: Iterable[str]) -> TimeBreakdown:
    """Split a run over HTTP, from the JSON lines its backends wrote when they were released."""
    routes = [route for line in timings_lines for route in json.loads(line)["routes"].values()]
    round_trip = sum(route["round_trip_seconds"] for route in routes)
    server = sum(route["server_seconds"] for route in routes)
    return TimeBreakdown(
        wall_seconds=wall_seconds,
        tango_seconds=wall_seconds - round_trip,
        between_processes_seconds=round_trip - server,
        raft_seconds=server,
        calls=sum(route["calls"] for route in routes),
    )


def breakdown_in_process(wall_seconds: float, solve_seconds: Sequence[float]) -> TimeBreakdown:
    """Split a run with RAFT in TANGO's process, from TANGO's ``solve_seconds`` of each step."""
    raft = sum(solve_seconds)
    return TimeBreakdown(
        wall_seconds=wall_seconds,
        tango_seconds=wall_seconds - raft,
        between_processes_seconds=None,
        raft_seconds=raft,
        calls=None,
    )


def markdown(breakdowns: Mapping[str, TimeBreakdown]) -> str:
    """Return the breakdowns as a Markdown table, one row per run, in seconds."""
    lines = [
        "| Run | Total (s) | TANGO process (s) | Between the processes (s) | RAFT (s) |",
        "|---|---|---|---|---|",
    ]
    for name, split in breakdowns.items():
        between = (
            "none" if split.between_processes_seconds is None else f"{split.between_processes_seconds:.1f}"
        )
        lines.append(
            f"| {name} | {split.wall_seconds:.1f} | {split.tango_seconds:.1f} | {between} "
            f"| {split.raft_seconds:.1f} |",
        )
    return "\n".join(lines)
