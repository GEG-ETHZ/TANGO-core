# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The ``Server-Timing`` header a module's server sends, and how TANGO's side reads it."""

from __future__ import annotations

import pytest

from tango_module_sdk.timing import server_seconds, server_timing_value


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


def test_the_value_a_server_writes_reads_back_as_the_same_time() -> None:
    """What ``server_timing_value`` writes, ``server_seconds`` reads back, to the microsecond."""
    written = server_timing_value(0.0423456)

    assert written == "app;dur=42.346"
    assert server_seconds(written) == pytest.approx(0.042346)
