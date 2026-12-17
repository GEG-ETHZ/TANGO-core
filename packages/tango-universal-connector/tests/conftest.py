# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Fixtures shared by the HTTP tests.

TANGO-core's ``tests`` and ``tests/unit`` folders are on the path (``pythonpath`` in
``pyproject.toml``), so these tests import TANGO's conformance and lifecycle tests, its
example site and its stand-in loop, and run them unchanged against the HTTP path. TANGO's
own ``fake_raft`` and ``raft_template`` fixtures are loaded from its ``tests/conftest.py``.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import fake_raft_model
import pytest
from fake_raft_model import FakeRaftModel
from live_server import serving
from served import ServedStandIn, serve_stand_in

from tango_raft_module.serve import raft_app


def tango_test_fixtures() -> ModuleType:
    """Load TANGO-core's ``tests/conftest.py`` under its own name, for its RAFT fixtures."""
    path = Path(fake_raft_model.__file__).with_name("conftest.py")
    spec = importlib.util.spec_from_file_location("tango_core_tests_conftest", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load TANGO-core's test fixtures from {path}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_tango_fixtures = tango_test_fixtures()
fake_raft = _tango_fixtures.fake_raft
"""TANGO's fixture: ``FakeRaftModel`` instead of RAFT, reset, in TANGO's repository root."""
raft_template = _tango_fixtures.raft_template
"""TANGO's fixture: a copy of the example RAFT template pointing at a stand-in mesh file."""
raft_in_process = _tango_fixtures.raft_in_process
"""TANGO's fixture: the RAFT module in TANGO's process on ``raft_template``'s folder."""


@pytest.fixture
def served_stand_in() -> ServedStandIn:
    """Return a reference server that gives every new session a fresh stand-in loop."""
    return serve_stand_in()


@pytest.fixture
def raft_server(fake_raft: type[FakeRaftModel], raft_template: Path) -> Iterator[str]:
    """Serve the RAFT module, on ``FakeRaftModel``, from ``raft_template`` on a real local port; yield the base URL."""
    del fake_raft
    with serving(raft_app(raft_template.parent)) as url:
        yield url
