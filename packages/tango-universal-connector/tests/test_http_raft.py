# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's loop wrapper, unchanged, reaching the RAFT module on a server over real HTTP; RAFT is ``FakeRaftModel`` here.

``connection: rest`` with the server's ``url`` is the one change to a TANGO config. TANGO's
lifecycle tests run with it, and a whole workflow records the same values as with RAFT
in its own process: RAFT's diagnostics included, wall time excluded.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
import test_model_wrapper_lifecycle as lifecycle
import yaml
from external_model_examples import EXAMPLE_CONFIG, example_geometry
from fake_raft_model import RAFT_MODULE_NAME, FakeRaftModel
from test_model_wrapper_lifecycle import RaftWrapperDriver

from tango_core.components.well.grouped_subsurface import ExternalLoopSubsurface
from tango_core.external.loop_connection import Connection, rest_loop_backend
from tango_core.external.loop_wrapper import ExternalLoopHistory, ExternalLoopWrapper
from tango_core.results_export import keep_external_outputs
from tango_core.workflows.workflow import Workflow
from tango_module_sdk.contract.routes import INFO
from tango_universal_connector.client import connect
from tango_universal_connector.errors import ExternalProtocolError

WALL_TIME_FIELDS = {"solve_seconds"}
"""History fields that measure wall time, which differs between any two runs."""

test_the_model_starts_on_the_first_trial = lifecycle.test_the_model_starts_on_the_first_trial
test_settings_that_disagree_with_tango_raise_a_config_error = (
    lifecycle.test_settings_that_disagree_with_tango_raise_a_config_error
)
test_accept_without_a_trial_raises = lifecycle.test_accept_without_a_trial_raises
test_repeated_trials_do_not_advance_time = lifecycle.test_repeated_trials_do_not_advance_time
test_accept_advances_time_by_the_last_trial_and_resets_the_counters = (
    lifecycle.test_accept_advances_time_by_the_last_trial_and_resets_the_counters
)
test_a_failed_trial_leaves_nothing_to_accept = lifecycle.test_a_failed_trial_leaves_nothing_to_accept
test_the_output_directory_cannot_change_after_the_first_trial = (
    lifecycle.test_the_output_directory_cannot_change_after_the_first_trial
)


class RaftOverHttpDriver(RaftWrapperDriver):
    """TANGO's RAFT driver over REST: the wrapper reaches the RAFT module on its server."""

    def __init__(self, template: Path, server_url: str) -> None:
        """Build the loop wrapper reaching the RAFT module at ``server_url``, which reads ``template``."""
        super().__init__(template)
        self.wrapper = ExternalLoopWrapper()
        self.wrapper.connect(RAFT_MODULE_NAME, rest_loop_backend(RAFT_MODULE_NAME, server_url), server_url)


@pytest.fixture
def driver(raft_template: Path, raft_server: str) -> RaftOverHttpDriver:
    """Return a driver whose RAFT wrapper reaches ``FakeRaftModel`` on a server, over real HTTP."""
    return RaftOverHttpDriver(raft_template, raft_server)


def raft_config(template: Path, num_tsteps: int, server_url: str | None) -> dict[str, Any]:
    """Return TANGO's RAFT example for ``num_tsteps`` steps: in process with ``template``, or on ``server_url``.

    The server at ``server_url`` was started with ``template``.
    """
    config: dict[str, Any] = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    config["sim_config"]["num_tsteps"] = num_tsteps
    loop = config["components"]["grouped_subsurface"]
    if server_url is None:
        loop["module_config"] = str(template)
    else:
        del loop["module_config"]
        loop["connection"] = Connection.REST.value
        loop["url"] = server_url
    return config


def run_loop(config: dict[str, Any]) -> ExternalLoopSubsurface:
    """Run the workflow of ``config`` and return its RAFT loop."""
    workflow = Workflow(copy.deepcopy(config))
    workflow.run()
    loop = workflow._orchestrator.components["grouped_subsurface"]  # noqa: SLF001
    assert isinstance(loop, ExternalLoopSubsurface)
    return loop


def recorded_values(history: ExternalLoopHistory) -> dict[str, Any]:
    """Return every history field of the RAFT wrapper except wall time."""
    return {name: value for name, value in vars(history).items() if name not in WALL_TIME_FIELDS}


def test_a_workflow_records_the_same_values_with_raft_in_process_and_over_http(
    raft_template: Path,
    raft_server: str,
) -> None:
    """Two steps of the RAFT example give the same loop and RAFT histories, diagnostics included."""
    in_process = run_loop(raft_config(raft_template, num_tsteps=2, server_url=None))
    over_http = run_loop(raft_config(raft_template, num_tsteps=2, server_url=raft_server))

    # The same computation, and floats cross JSON unchanged: exact equality is the check.
    assert recorded_values(over_http.loop_model.history) == recorded_values(in_process.loop_model.history)
    assert vars(over_http.history) == vars(in_process.history)
    assert over_http.loop_model.history.s_nodes[0], "RAFT's well profile was not recorded"
    assert over_http.loop_model.history.statistics.values, "RAFT's statistics were not recorded"


def test_raft_on_a_server_keeps_its_own_files_there(
    raft_template: Path,
    raft_server: str,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """``--save-dir`` asks no output directory of a RAFT on a server, says so, and the run goes on."""
    workflow = Workflow(raft_config(raft_template, num_tsteps=1, server_url=raft_server))

    with caplog.at_level(logging.WARNING):
        directories = keep_external_outputs(workflow, tmp_path, "demo")
    workflow.run()

    assert directories == []
    assert "server" in caplog.text


def test_diagnostics_before_any_trial_are_a_protocol_error(raft_server: str) -> None:
    """RAFT's diagnostics belong to a trial; before the first one the server refuses."""
    backend = connect(raft_server)
    backend.describe(example_geometry())

    with pytest.raises(ExternalProtocolError, match="no trial"):
        backend.diagnostics()


def test_connect_reaches_the_server_with_a_timeout_long_enough_for_a_trial(raft_server: str) -> None:
    """``connect`` gives the client the server's URL and a read timeout of at least an hour."""
    backend = connect(raft_server)
    info = httpx.get(f"{raft_server}{INFO.path}").json()

    assert info["model"] == "RAFT"
    assert backend.read_timeout_seconds is not None
    assert backend.read_timeout_seconds >= 3600.0
    assert FakeRaftModel.instances == []
