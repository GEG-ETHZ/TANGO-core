# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How the loop wrapper treats RAFT's diagnostics.

The wrapper reads RAFT's step statistics and well profile through ``diagnostics()``, which the
RAFT module answers with the subsurface-loop contract's ``LoopTrialDiagnostics`` (its own tests,
in ``modules/raft/tests``, check the message). These tests need the RAFT module, which the dev
environment installs; without it they are skipped.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from external_model_examples import example_common
from fake_raft_model import FakeRaftModel
from test_model_wrapper_lifecycle import RaftWrapperDriver

from tango_core.core.errors import ConvergenceError
from tango_module_sdk.contract.envelope import ModelConvergenceError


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

    with pytest.raises(RuntimeError, match="no raft trial to accept"):
        driver.accept()
