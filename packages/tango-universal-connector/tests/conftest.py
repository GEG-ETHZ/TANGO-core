# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Fixtures shared by the HTTP tests.

TANGO-core's ``tests`` and ``tests/unit`` folders are on the path (``pythonpath`` in
``pyproject.toml``), so these tests import TANGO's conformance and lifecycle tests, its
example site and its stand-in loops, and run them unchanged against the HTTP path. TANGO's
own ``profiled_loop`` fixtures are loaded from its ``tests/conftest.py``.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import profiled_loop
import pytest
from live_server import serving
from profiled_loop import ProfiledLoop
from served import ServedStandIn, serve_stand_in
from stand_in_modules import PROFILED_LOOP

from tango_module_sdk.server import create_subsurface_loop_app


def tango_test_fixtures() -> ModuleType:
    """Load TANGO-core's ``tests/conftest.py`` under its own name, for its stand-in module fixtures."""
    path = Path(profiled_loop.__file__).with_name("conftest.py")
    spec = importlib.util.spec_from_file_location("tango_core_tests_conftest", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load TANGO-core's test fixtures from {path}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_tango_fixtures = tango_test_fixtures()
stand_in_modules_installed = _tango_fixtures.stand_in_modules_installed
"""TANGO's fixture: the stand-in modules as the installed modules."""
profiled_loop_template = _tango_fixtures.profiled_loop_template
"""TANGO's fixture: a template folder for the profiled loop, which it never reads."""
profiled_loop_in_process = _tango_fixtures.profiled_loop
"""TANGO's fixture: the profiled loop in TANGO's process, every switch reset."""


@pytest.fixture
def served_stand_in() -> ServedStandIn:
    """Return a reference server that gives every new session a fresh stand-in loop."""
    return serve_stand_in()


@pytest.fixture
def loop_server(profiled_loop_in_process: type[ProfiledLoop], profiled_loop_template: Path) -> Iterator[str]:
    """Serve the profiled loop module from its template folder on a real local port; yield the base URL.

    The same loop runs in TANGO's process too, as the modules file in force says, so a test can
    compare the two.
    """
    del profiled_loop_in_process
    app = create_subsurface_loop_app(lambda: PROFILED_LOOP.create(profiled_loop_template), PROFILED_LOOP.name)
    with serving(app) as url:
        yield url
