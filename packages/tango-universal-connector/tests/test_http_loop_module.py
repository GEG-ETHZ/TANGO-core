# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's loop wrapper, unchanged, reaching a loop module on a server over real HTTP.

The module is TANGO's profiled stand-in loop, which reports its well profile and a statistic as
a real loop module does. The modules file says the module runs on a server; the TANGO config
does not change. TANGO's lifecycle tests run that way, and a whole workflow records the same
values as with the module in TANGO's process: its diagnostics included, wall time excluded.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
import test_model_wrapper_lifecycle as lifecycle
from external_model_examples import example_config, example_setup, in_process_modules
from profiled_loop import PROFILED_LOOP_NAME, ProfiledLoop
from test_model_wrapper_lifecycle import LoopWrapperDriver

from tango_core.components.well.grouped_subsurface import ExternalLoopSubsurface
from tango_core.external.loop_connection import rest_loop_backend
from tango_core.external.loop_wrapper import ExternalLoopHistory, ExternalLoopWrapper
from tango_core.external.module_servers import using_modules
from tango_core.external.modules_file import ModulesFile, RunMode, RunningServer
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


class LoopOverHttpDriver(LoopWrapperDriver):
    """TANGO's loop-module driver over REST: the wrapper reaches the module on its server."""

    def __init__(self, template_dir: Path, server_url: str) -> None:
        """Build the loop wrapper reaching the module at ``server_url``, which was started on ``template_dir``."""
        super().__init__(template_dir)
        self.wrapper = ExternalLoopWrapper()
        self.wrapper.connect(
            PROFILED_LOOP_NAME,
            rest_loop_backend(PROFILED_LOOP_NAME, server_url),
            server_url,
        )

    def trial_starts(self) -> list[float]:
        """Return the start of every trial the module ran on its server."""
        return list(ProfiledLoop.instances[-1].trial_starts) if ProfiledLoop.instances else []

    def started(self) -> bool:
        """Return whether the module on the server has started; the server builds it per session."""
        return bool(ProfiledLoop.instances) and ProfiledLoop.instances[-1].started


@pytest.fixture
def driver(profiled_loop_template: Path, loop_server: str) -> LoopOverHttpDriver:
    """Return a driver whose wrapper reaches the profiled loop on a server, over real HTTP."""
    driver = LoopOverHttpDriver(profiled_loop_template, loop_server)
    ProfiledLoop.instances.clear()  # the in-process model the base driver built is not the one under test
    return driver


def loop_config(num_tsteps: int) -> dict[str, Any]:
    """Return TANGO's external-loop example for ``num_tsteps`` steps; the modules file says where the module runs."""
    config = example_config()
    config["sim_config"]["num_tsteps"] = num_tsteps
    return config


def loop_modules(template_dir: Path, server_url: str | None) -> ModulesFile:
    """Return a modules file running the module in process on ``template_dir``, or on the server at ``server_url``."""
    if server_url is None:
        return in_process_modules(PROFILED_LOOP_NAME, template_dir)
    return ModulesFile({PROFILED_LOOP_NAME: RunningServer(run=RunMode.RUNNING_SERVER, url=server_url)})


def run_loop(config: dict[str, Any], modules: ModulesFile) -> ExternalLoopSubsurface:
    """Run the workflow of ``config`` with ``modules`` in force and return its loop."""
    with using_modules(modules):
        workflow = Workflow(copy.deepcopy(config))
        workflow.run()
    loop = workflow._orchestrator.components["grouped_subsurface"]
    assert isinstance(loop, ExternalLoopSubsurface)
    return loop


def recorded_values(history: ExternalLoopHistory) -> dict[str, Any]:
    """Return every history field of the loop wrapper except wall time."""
    return {name: value for name, value in vars(history).items() if name not in WALL_TIME_FIELDS}


def test_a_workflow_records_the_same_values_in_process_and_over_http(
    profiled_loop_template: Path,
    loop_server: str,
) -> None:
    """Two steps of the example give the same loop and module histories, diagnostics included."""
    in_process = run_loop(loop_config(num_tsteps=2), loop_modules(profiled_loop_template, server_url=None))
    over_http = run_loop(
        loop_config(num_tsteps=2),
        loop_modules(profiled_loop_template, server_url=loop_server),
    )

    # The same computation, and floats cross JSON unchanged: exact equality is the check.
    assert recorded_values(over_http.loop_model.history) == recorded_values(in_process.loop_model.history)
    assert vars(over_http.history) == vars(in_process.history)
    assert over_http.loop_model.history.s_nodes[0], "the module's well profile was not recorded"
    assert over_http.loop_model.history.statistics.values, "the module's statistics were not recorded"


def test_a_module_on_a_server_keeps_its_own_files_there(
    profiled_loop_template: Path,
    loop_server: str,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """``--save-dir`` asks no output directory of a module on a server, says so, and the run goes on."""
    with using_modules(loop_modules(profiled_loop_template, server_url=loop_server)):
        workflow = Workflow(loop_config(num_tsteps=1))
        with caplog.at_level(logging.WARNING):
            directories = keep_external_outputs(workflow, tmp_path, "demo")
        workflow.run()

    assert directories == []
    assert "server" in caplog.text


def test_diagnostics_before_any_trial_are_a_protocol_error(loop_server: str) -> None:
    """A module's diagnostics belong to a trial; before the first one the server refuses."""
    backend = connect(loop_server)
    backend.describe(example_setup())

    with pytest.raises(ExternalProtocolError, match="no trial"):
        backend.diagnostics()


def test_connect_reaches_the_server_with_a_timeout_long_enough_for_a_trial(loop_server: str) -> None:
    """``connect`` gives the client the server's URL and a read timeout of at least an hour."""
    backend = connect(loop_server)
    info = httpx.get(f"{loop_server}{INFO.path}").json()

    assert info["model"] == "profiled loop"
    assert backend.read_timeout_seconds is not None
    assert backend.read_timeout_seconds >= 3600.0
    assert ProfiledLoop.instances == []
