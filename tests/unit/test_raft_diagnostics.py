# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RAFT's step statistics and well profile travel as one message, whatever reaches RAFT.

``RaftWrapper`` reads them through ``diagnostics()``, which ``RaftBackend``
answers with a ``RaftTrialDiagnostics`` message. A backend in another process
answers with the same message as JSON, so the wrapper records the same values
either way.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from external_model_examples import ONE_YEAR, example_common, example_geometry, example_trial_inputs
from fake_raft_model import FakeRaftModel
from test_model_wrapper_lifecycle import RaftWrapperDriver

from tango_core.core.errors import ConfigError, ConvergenceError
from tango_core.external.raft_messages import RaftTrialDiagnostics
from tango_core.external.raft_wrapper import RaftBackend, RaftWrapper


def started_raft(template: Path, run_dir: Path) -> RaftBackend:
    """Return a RAFT backend on ``FakeRaftModel`` for the example loop, started in ``run_dir``."""
    backend = RaftBackend(template=str(template))
    backend.describe(example_geometry())
    run_dir.mkdir()
    backend.start(run_dir, None)
    return backend


def test_diagnostics_report_the_last_trials_statistics_and_well_profile(
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
    tmp_path: Path,
) -> None:
    """After a trial, the backend reports RAFT's statistics and its profile along the well for that trial."""
    backend = started_raft(raft_template, tmp_path / "run")
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())

    diagnostics = backend.diagnostics()

    model = fake_raft.instances[0]
    (profile,) = model.well_profiles()
    stats = diagnostics.stats
    assert stats.accepted_steps == model.solve_stats.accepted_steps
    assert stats.attempts == model.solve_stats.attempts
    assert stats.dt_min_proceeds == model.solve_stats.dt_min_proceeds
    assert list(stats.dt_accepted) == model.solve_stats.dt_accepted
    well = diagnostics.well_profile
    assert list(well.s) == profile.s
    assert list(well.p) == profile.p
    assert list(well.T) == profile.T
    assert list(well.s_mid) == profile.s_mid
    assert list(well.q) == profile.q
    assert list(well.reynolds) == profile.reynolds
    assert list(well.heat_transfer_coefficient) == profile.heat_transfer_coefficient


def test_diagnostics_arrive_unchanged_through_json(
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
    tmp_path: Path,
) -> None:
    """The message a backend in another process sends as JSON validates back to the same values."""
    del fake_raft
    backend = started_raft(raft_template, tmp_path / "run")
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    diagnostics = backend.diagnostics()

    assert RaftTrialDiagnostics.model_validate_json(diagnostics.model_dump_json()) == diagnostics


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
    """A trial counts only once everything about it is recorded; otherwise accept refuses, as after any failure."""
    del fake_raft
    driver = RaftWrapperDriver(raft_template)
    driver.prepare(example_common())
    driver.trial()

    def unreadable(self: RaftBackend) -> None:
        del self
        raise ConvergenceError("RAFT's diagnostics could not be read.")

    monkeypatch.setattr(RaftBackend, "diagnostics", unreadable)
    with pytest.raises(ConvergenceError, match="diagnostics"):
        driver.trial()

    with pytest.raises(RuntimeError, match="no RAFT trial to accept"):
        driver.accept()
