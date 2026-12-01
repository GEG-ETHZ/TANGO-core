"""Fixtures shared by the HTTP tests.

TANGO-core's ``tests`` and ``tests/unit`` folders are on the path (``pythonpath`` in
``pyproject.toml``), so these tests import TANGO's conformance and lifecycle tests, its
example site and its stand-in loop, and run them unchanged against the HTTP path.
"""

from __future__ import annotations

import pytest
from served import ServedStandIn, serve_stand_in


@pytest.fixture
def served_stand_in() -> ServedStandIn:
    """Return a reference server that gives every new session a fresh stand-in loop."""
    return serve_stand_in()
