# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How ``RaftWrapper`` treats RAFT's diagnostics, and reaching RAFT on a server.

``RaftWrapper`` reads RAFT's step statistics and well profile through ``diagnostics()``, which the
RAFT module answers with the subsurface-loop contract's ``LoopTrialDiagnostics`` (its own tests,
in ``modules/raft/tests``, check the message). These tests need the RAFT module, which the dev
environment installs; without it they are skipped.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from external_model_examples import example_common, example_geometry
from fake_raft_model import FakeRaftModel
from test_model_wrapper_lifecycle import RaftWrapperDriver

from tango_core.core.errors import ConfigError, ConvergenceError
from tango_core.external.raft_wrapper import RaftWrapper
from tango_module_sdk.contract.envelope import ModelConvergenceError


def test_a_server_url_without_the_connector_package_is_a_config_error(
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``raft.server_url`` needs the connector package; without it the workflow is refused when built."""
    monkeypatch.setitem(sys.modules, "tango_universal_connector", None)
    wrapper = RaftWrapper(template=str(raft_template), server_url="http://127.0.0.1:8765")

    with pytest.raises(ConfigError, match="tango-universal-connector"):
        wrapper.prepare(example_common(), example_geometry())
    assert fake_raft.instances == []


def test_a_trial_whose_diagnostics_cannot_be_read_leaves_nothing_to_accept(
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A trial counts only once everything about it is recorded; otherwise accept refuses, as after any failure.

    The RAFT module's own convergence error reaches TANGO as ``ConvergenceError``.
    """
    del fake_raft
    from tango_raft_module.backend import (
        RaftBackend,  # noqa: PLC0415 -- the fake_raft fixture checked it is installed
    )

    driver = RaftWrapperDriver(raft_template)
    driver.prepare(example_common())
    driver.trial()

    def unreadable(self: RaftBackend) -> None:
        del self
        raise ModelConvergenceError("RAFT's diagnostics could not be read.")

    monkeypatch.setattr(RaftBackend, "diagnostics", unreadable)
    with pytest.raises(ConvergenceError, match="diagnostics"):
        driver.trial()

    with pytest.raises(RuntimeError, match="no RAFT trial to accept"):
        driver.accept()
