# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RAFT's entry, as TANGO finds it once the package is installed, and the package's independence."""

from __future__ import annotations

import ast
from importlib.metadata import entry_points
from pathlib import Path

from tango_module_sdk.modules import MODULE_ENTRY_POINT_GROUP, SubsurfaceLoopModule
from tango_module_sdk.sessions import RepeatableModel, ReportsDiagnostics
from tango_raft_module.module import RAFT

PACKAGE_DIR = Path(__file__).resolve().parents[1] / "src" / "tango_raft_module"
"""The package's sources."""


def test_the_installed_package_registers_raft_as_a_subsurface_loop() -> None:
    """The ``raft`` entry point names ``RAFT``, a subsurface-loop module's entry."""
    (entry_point,) = entry_points(group=MODULE_ENTRY_POINT_GROUP).select(name="raft")

    assert entry_point.load() is RAFT
    assert isinstance(RAFT, SubsurfaceLoopModule)


def test_the_entry_builds_a_repeatable_model_that_reports_diagnostics(raft_template: Path) -> None:
    """``create`` builds RAFT with its kind's interface; it reads nothing until ``describe``."""
    model = RAFT.create(raft_template.parent)

    assert isinstance(model, RepeatableModel)
    assert isinstance(model, ReportsDiagnostics)


def test_no_source_file_imports_tango_core() -> None:
    """The module needs the SDK only: TANGO loads it, never the other way round."""
    importers = []
    for path in sorted(PACKAGE_DIR.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                names = [node.module]
            if any(name.split(".")[0] == "tango_core" for name in names):
                importers.append(path.name)

    assert importers == []
