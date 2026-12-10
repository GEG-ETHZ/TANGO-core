# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Pytest configuration shared by every test, and a stand-in for RAFT (see ``fake_raft_model``).

The ``fake_raft`` fixture puts the stand-in into the RAFT module (``modules/raft``); a test that
uses it is skipped where the module is not installed (``uv pip install .`` without the dev group).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import matplotlib
import pytest
import yaml
from external_model_examples import in_process_modules
from fake_raft_model import (
    RAFT_MODULE_NAME,
    RAFT_TEMPLATE,
    RAFT_TEMPLATE_NAME,
    FakeRaftModel,
    FakeTimestepError,
)

from tango_core.external.module_servers import using_modules

# Tests only write figures to files. A non-interactive backend avoids
# opening a GUI toolkit, which fails on runners without a working Tk
# install (GitHub's hosted Windows runners). None of the imports above
# loads matplotlib.pyplot, so this still takes effect before any figure.
matplotlib.use("Agg")

_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def fake_raft(monkeypatch: pytest.MonkeyPatch) -> type[FakeRaftModel]:
    """Use ``FakeRaftModel`` instead of RAFT (reset), and run from the repository root (RAFT template paths)."""
    raft_backend = pytest.importorskip(
        "tango_raft_module.backend",
        reason="the RAFT module (modules/raft) is not installed",
    )
    FakeRaftModel.instances = []
    FakeRaftModel.flow_factor = 1.0
    FakeRaftModel.outlet_temperature_k = None
    FakeRaftModel.fail = False
    FakeRaftModel.dt_min_proceeds = 0
    monkeypatch.setattr(raft_backend, "raft_model_class", lambda: FakeRaftModel)
    monkeypatch.setattr(raft_backend, "raft_timestep_error", lambda: FakeTimestepError)
    monkeypatch.chdir(_ROOT)
    return FakeRaftModel


@pytest.fixture
def raft_template(tmp_path: Path) -> Path:
    """A copy of the example's RAFT template, under its own name, pointing at a stand-in mesh file."""
    template = yaml.safe_load(RAFT_TEMPLATE.read_text(encoding="utf-8"))
    (tmp_path / "mesh.msh").write_text("stand-in mesh: FakeRaftModel never reads it\n", encoding="utf-8")
    template["mesh"]["file"] = "mesh.msh"
    path = tmp_path / RAFT_TEMPLATE_NAME
    path.write_text(yaml.safe_dump(template), encoding="utf-8")
    return path


@pytest.fixture
def raft_in_process(raft_template: Path) -> Iterator[None]:
    """Run the RAFT module in TANGO's process on ``raft_template``'s folder, as a modules file would say."""
    with using_modules(in_process_modules(RAFT_MODULE_NAME, raft_template.parent)):
        yield
