# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The ``Server-Timing`` header: how long the server spent on a request, written and read.

A module's server answers every request with the standard ``Server-Timing`` header,
``app;dur=<ms>``: the time from receiving the request to having its answer ready. TANGO's side
reads it back and compares it with its own time for the call.
"""

from __future__ import annotations

SERVER_TIMING_HEADER = "Server-Timing"
"""The standard header that carries the server's own time."""
SERVER_METRIC = "app"
"""The metric in that header for the time the server spent on the request."""
DURATION_PARAMETER = "dur"
"""The metric's parameter that holds the duration, in milliseconds."""
MILLISECONDS_PER_SECOND = 1000.0


def server_timing_value(seconds: float) -> str:
    """Return the ``Server-Timing`` value the server sends for ``seconds`` spent on a request."""
    return f"{SERVER_METRIC};{DURATION_PARAMETER}={seconds * MILLISECONDS_PER_SECOND:.3f}"


def server_seconds(header: str | None) -> float | None:
    """Return the server's time (s) in a ``Server-Timing`` header; ``None`` without a valid ``app`` metric."""
    for metric in (header or "").split(","):
        name, *parameters = (part.strip() for part in metric.split(";"))
        if name != SERVER_METRIC:
            continue
        for parameter in parameters:
            key, _, value = parameter.partition("=")
            if key == DURATION_PARAMETER:
                try:
                    return float(value) / MILLISECONDS_PER_SECOND
                except ValueError:
                    return None
    return None
