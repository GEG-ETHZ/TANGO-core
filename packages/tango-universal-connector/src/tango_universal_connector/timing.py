# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How long each call to the server takes, from TANGO's side, and how much of it the server spends.

The server answers every request with the standard ``Server-Timing`` header, ``app;dur=<ms>``:
the time from receiving the request to having its answer ready. The client times each call
from sending the request to having the whole answer. The difference is the time between the
two processes: the network, HTTP, and the JSON on both sides outside the server's timer.

``TimingLog`` keeps one backend's totals by route. When the backend is released, it logs them
and, if ``TANGO_UNIVERSAL_CONNECTOR_TIMINGS`` names a file, appends them to it as one JSON line, so a
TANGO run in another process can hand its timings over.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from types import MappingProxyType

SERVER_TIMING_HEADER = "Server-Timing"
"""The standard header that carries the server's own time."""
SERVER_METRIC = "app"
"""The metric in that header for the time the server spent on the request."""
TIMINGS_FILE_ENV = "TANGO_UNIVERSAL_CONNECTOR_TIMINGS"
"""Environment variable naming a file each released backend appends its timings to."""
MILLISECONDS_PER_SECOND = 1000.0

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CallTimings:
    """The calls to one route, and the time they took."""

    calls: int = 0
    """Calls answered by the server."""
    round_trip_seconds: float = 0.0
    """Time (s) from sending each request to having its whole answer, summed."""
    server_seconds: float = 0.0
    """Time (s) the server reported spending on those requests, summed."""
    calls_without_server_time: int = 0
    """Calls whose answer reported no server time; their server part is unknown, not zero."""

    @property
    def between_processes_seconds(self) -> float:
        """Time (s) between the processes: the network, HTTP, and JSON outside the server's timer."""
        return self.round_trip_seconds - self.server_seconds

    def plus(self, round_trip_seconds: float, server_seconds: float | None) -> CallTimings:
        """Return these timings with one more call."""
        return CallTimings(
            calls=self.calls + 1,
            round_trip_seconds=self.round_trip_seconds + round_trip_seconds,
            server_seconds=self.server_seconds + (server_seconds or 0.0),
            calls_without_server_time=self.calls_without_server_time + (server_seconds is None),
        )


def server_timing_value(seconds: float) -> str:
    """Return the ``Server-Timing`` value the server sends for ``seconds`` spent on a request."""
    return f"{SERVER_METRIC};dur={seconds * MILLISECONDS_PER_SECOND:.3f}"


def server_seconds(header: str | None) -> float | None:
    """Return the server's time (s) in a ``Server-Timing`` header; ``None`` without a valid ``app`` metric."""
    for metric in (header or "").split(","):
        name, *parameters = (part.strip() for part in metric.split(";"))
        if name != SERVER_METRIC:
            continue
        for parameter in parameters:
            key, _, value = parameter.partition("=")
            if key == "dur":
                try:
                    return float(value) / MILLISECONDS_PER_SECOND
                except ValueError:
                    return None
    return None


class TimingLog:
    """One backend's call timings, by route such as ``POST /v1/sessions/{session_id}/trial``."""

    def __init__(self) -> None:
        """Start with no calls."""
        self._by_route: dict[str, CallTimings] = {}

    @property
    def by_route(self) -> Mapping[str, CallTimings]:
        """The timings so far, by route; a read-only view."""
        return MappingProxyType(self._by_route)

    def record(self, route: str, round_trip_seconds: float, server_seconds: float | None) -> None:
        """Add one answered call to ``route``."""
        previous = self._by_route.get(route, CallTimings())
        self._by_route = {**self._by_route, route: previous.plus(round_trip_seconds, server_seconds)}

    def report(self) -> None:
        """Log the totals, and append them to the file ``TANGO_UNIVERSAL_CONNECTOR_TIMINGS`` names, if any."""
        calls = sum(timings.calls for timings in self._by_route.values())
        round_trip = sum(timings.round_trip_seconds for timings in self._by_route.values())
        server = sum(timings.server_seconds for timings in self._by_route.values())
        logger.info(
            "%d calls to the model's server took %.3f s, of which the server spent %.3f s.",
            calls,
            round_trip,
            server,
        )
        target = os.environ.get(TIMINGS_FILE_ENV)
        if not target:
            return
        line = json.dumps({"routes": {route: asdict(timings) for route, timings in self._by_route.items()}})
        try:
            with Path(target).open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError as error:
            logger.warning("Could not write the call timings to %s: %s", target, error)
