# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Pytest configuration shared by every test, and the stand-in loop modules the tests install.

``stand_in_modules_installed`` makes the stand-in modules (``stand_in_modules``) the installed
modules, as their packages would register them under the ``tango.modules`` entry-point group.
``profiled_loop`` also runs the profiled stand-in loop (``profiled_loop``) in TANGO's process,
as a modules file would say, and resets its switches.
"""

from __future__ import annotations

from collections.abc import Iterator
from importlib.metadata import EntryPoint, EntryPoints
from pathlib import Path

import matplotlib
import pytest
from external_model_examples import in_process_modules
from profiled_loop import PROFILED_LOOP_NAME, PROFILED_LOOP_TEMPLATE, ProfiledLoop, reset_profiled_loop
from stand_in_modules import STAND_IN_ENTRY_POINTS

from tango_core.external import module_log_levels, modules
from tango_core.external.module_servers import using_modules
from tango_module_sdk.modules import MODULE_ENTRY_POINT_GROUP

# Tests only write figures to files. A non-interactive backend avoids
# opening a GUI toolkit, which fails on runners without a working Tk
# install (GitHub's hosted Windows runners). None of the imports above
# loads matplotlib.pyplot, so this still takes effect before any figure.
matplotlib.use("Agg")


def stand_in_entry_points() -> EntryPoints:
    """Return the stand-in modules as installed entry points."""
    return EntryPoints(
        EntryPoint(name=name, value=value, group=MODULE_ENTRY_POINT_GROUP)
        for name, value in STAND_IN_ENTRY_POINTS.items()
    )


@pytest.fixture
def stand_in_modules_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the stand-in modules the installed modules, for loading them and for asking their log levels."""
    installed = stand_in_entry_points()

    def entry_points(*, group: str) -> EntryPoints:
        assert group == MODULE_ENTRY_POINT_GROUP
        return installed

    monkeypatch.setattr(modules, "entry_points", entry_points)
    monkeypatch.setattr(module_log_levels, "entry_points", entry_points)


@pytest.fixture
def profiled_loop_template(tmp_path: Path) -> Path:
    """A template folder holding the profiled loop's template, which it never reads."""
    folder = tmp_path / "profiled_loop_templates"
    folder.mkdir()
    (folder / PROFILED_LOOP_TEMPLATE).write_text("profiled loop: nothing to read\n", encoding="utf-8")
    return folder


@pytest.fixture
def profiled_loop(
    stand_in_modules_installed: None,
    profiled_loop_template: Path,
) -> Iterator[type[ProfiledLoop]]:
    """Run the profiled loop in TANGO's process on its template folder, every switch reset."""
    del stand_in_modules_installed
    loop = reset_profiled_loop()
    with using_modules(in_process_modules(PROFILED_LOOP_NAME, profiled_loop_template)):
        yield loop
    reset_profiled_loop()
