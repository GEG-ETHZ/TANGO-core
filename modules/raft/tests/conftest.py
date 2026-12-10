# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The RAFT module's tests run on TANGO's stand-in for RAFT (``fake_raft_model`` in the repository's tests/)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fake_raft_model import RAFT_TEMPLATE, FakeRaftModel, FakeTimestepError

import tango_raft_module.backend as raft_backend


@pytest.fixture
def fake_raft(monkeypatch: pytest.MonkeyPatch) -> type[FakeRaftModel]:
    """Use ``FakeRaftModel`` instead of RAFT, reset."""
    FakeRaftModel.instances = []
    FakeRaftModel.flow_factor = 1.0
    FakeRaftModel.outlet_temperature_k = None
    FakeRaftModel.fail = False
    FakeRaftModel.dt_min_proceeds = 0
    monkeypatch.setattr(raft_backend, "raft_model_class", lambda: FakeRaftModel)
    monkeypatch.setattr(raft_backend, "raft_timestep_error", lambda: FakeTimestepError)
    return FakeRaftModel


@pytest.fixture
def raft_template(tmp_path: Path) -> Path:
    """A copy of TANGO's example RAFT template pointing at a stand-in mesh file, alone in its template folder."""
    template = yaml.safe_load(RAFT_TEMPLATE.read_text(encoding="utf-8"))
    (tmp_path / "mesh.msh").write_text("stand-in mesh: FakeRaftModel never reads it\n", encoding="utf-8")
    template["mesh"]["file"] = "mesh.msh"
    path = tmp_path / "template.yaml"
    path.write_text(yaml.safe_dump(template), encoding="utf-8")
    return path
