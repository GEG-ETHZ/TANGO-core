# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Every external-model wrapper runs the same lifecycle: these tests run against each wrapper with pytest parameters.

The loop wrapper around the RAFT module runs on ``FakeRaftModel`` through the
signatures ``ExternalLoopSubsurface`` calls; the stand-in wrapper runs on the
stand-in loop. Each driver below adapts one wrapper to the steps the tests take, and
calls ``mark_all_stale()`` before each trial, as the orchestrator does.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import pytest
from external_model_examples import (
    INJECTION_MASS_RATE,
    INJECTION_PRESSURE_GUESS,
    INJECTION_TEMPERATURE,
    ONE_YEAR,
    PRODUCTION_PRESSURE,
    example_common,
    example_geometry,
    example_geometry_kwargs,
    example_settings,
    example_trial_inputs,
    initial_rock_temperature,
)
from fake_raft_model import RAFT_MODULE_NAME, FakeRaftModel

from tango_core.core.errors import ConfigError, TangoError
from tango_core.core.fluid_state import FluidState
from tango_core.core.specs import Common
from tango_core.core.stream import Stream
from tango_core.external.loop_connection import in_process_loop_backend
from tango_core.external.loop_wrapper import ExternalLoopWrapper
from tango_module_sdk.contract.subsurface_loop import LoopGeometry


class WrapperDriver(Protocol):
    """The steps the lifecycle tests take, whatever the wrapper's own signatures."""

    def prepare(self, common: Common) -> None:
        """Check the model against ``common`` and the example loop, as when a workflow is built."""

    def trial(self) -> None:
        """Run one one-year trial with the example inputs."""

    def accept(self) -> None:
        """Accept the last trial."""

    def set_output_dir(self, directory: Path) -> None:
        """Ask the wrapper to keep the model's files in ``directory``."""

    def trial_solves(self) -> float:
        """Return the trial count the last accept recorded."""

    def trial_starts(self) -> list[float]:
        """Return the start time (s) of every trial the model ran."""

    def started(self) -> bool:
        """Return whether the model has started."""

    def set_failing(self, failing: bool) -> None:
        """Make every following trial fail (``True``), or succeed again (``False``)."""


class RaftWrapperDriver:
    """Drives the loop wrapper around the RAFT module, in process on ``FakeRaftModel``, through its own signatures."""

    def __init__(self, template: Path) -> None:
        """Build a wrapper reaching the RAFT module in process, reading ``template``."""
        self.wrapper = ExternalLoopWrapper()
        self.wrapper.connect(RAFT_MODULE_NAME, in_process_loop_backend(RAFT_MODULE_NAME, template))
        self.common: Common | None = None

    def prepare(self, common: Common) -> None:
        """Prepare RAFT for the example loop."""
        self.common = common
        self.wrapper.prepare(common, LoopGeometry(**example_geometry_kwargs()))

    def trial(self) -> None:
        """Solve one year from an inlet stream at the example's injection temperature."""
        if self.common is None:
            raise RuntimeError("RaftWrapperDriver.trial() called before prepare().")
        inlet_enthalpy = FluidState.with_PT(
            self.common.fluid_name,
            INJECTION_PRESSURE_GUESS,
            INJECTION_TEMPERATURE,
            self.common.coolprop_backend,
        ).H
        inlet = Stream.fresh(h=inlet_enthalpy, P=INJECTION_PRESSURE_GUESS, mass_rate=INJECTION_MASS_RATE)
        self.wrapper.mark_all_stale()
        self.wrapper.solve(inlet, ONE_YEAR, PRODUCTION_PRESSURE)

    def accept(self) -> None:
        """Accept RAFT's last trial."""
        self.wrapper.accept()

    def set_output_dir(self, directory: Path) -> None:
        """Ask RAFT to keep its files in ``directory``."""
        self.wrapper.set_output_dir(directory)

    def trial_solves(self) -> float:
        """Return the trial count in RAFT's state."""
        return self.wrapper.state.trial_solves.get_fresh()

    def trial_starts(self) -> list[float]:
        """Return the start of every trial ``FakeRaftModel`` ran."""
        if not FakeRaftModel.instances:
            return []
        return [start for start, _ in FakeRaftModel.instances[0].solves]

    def started(self) -> bool:
        """Return whether ``FakeRaftModel`` has started."""
        return bool(FakeRaftModel.instances)

    def set_failing(self, failing: bool) -> None:
        """Make ``FakeRaftModel`` fail every trial, or stop failing."""
        FakeRaftModel.fail = failing


class StandInWrapperDriver:
    """Drives the stand-in wrapper on a fresh stand-in loop."""

    def __init__(self) -> None:
        """Build a stand-in loop at the example site and a wrapper around it."""
        from stand_in_loop import StandInBackend  # noqa: PLC0415
        from stand_in_wrapper import StandInWrapper  # noqa: PLC0415

        self.backend = StandInBackend(example_settings(), initial_rock_temperature())
        self.wrapper = StandInWrapper.around(self.backend)

    def prepare(self, common: Common) -> None:
        """Prepare the stand-in for the example loop."""
        self.wrapper.prepare(common, example_geometry())

    def trial(self) -> None:
        """Solve one year with the example inputs."""
        self.wrapper.mark_all_stale()
        self.wrapper.solve(example_trial_inputs(), ONE_YEAR)

    def accept(self) -> None:
        """Accept the stand-in's last trial."""
        self.wrapper.accept()

    def set_output_dir(self, directory: Path) -> None:
        """Ask the stand-in to keep its files in ``directory``."""
        self.wrapper.set_output_dir(directory)

    def trial_solves(self) -> float:
        """Return the trial count in the stand-in's state."""
        return self.wrapper.state.trial_solves.get_fresh()

    def trial_starts(self) -> list[float]:
        """Return the start of every trial the stand-in ran."""
        return list(self.backend.trial_starts)

    def started(self) -> bool:
        """Return whether the stand-in has started."""
        return self.backend.started

    def set_failing(self, failing: bool) -> None:
        """Make the stand-in fail every trial, or stop failing."""
        self.backend.fail = failing


@pytest.fixture(params=["raft", "stand_in"])
def driver(
    request: pytest.FixtureRequest,
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
) -> WrapperDriver:
    """Return a driver for one wrapper; every test runs once per wrapper."""
    if request.param == "raft":
        return RaftWrapperDriver(raft_template)
    return StandInWrapperDriver()


def test_the_model_starts_on_the_first_trial(driver: WrapperDriver) -> None:
    """Preparing checks the model but starts nothing; the first trial starts it."""
    driver.prepare(example_common())
    assert not driver.started()
    driver.trial()
    assert driver.started()


def test_settings_that_disagree_with_tango_raise_a_config_error(driver: WrapperDriver) -> None:
    """A model set up for another site is refused when the workflow is built, before it starts."""
    other_site = example_common().model_copy(update={"rock_density": 2700.0})
    with pytest.raises(ConfigError):
        driver.prepare(other_site)
    assert not driver.started()


def test_accept_without_a_trial_raises(driver: WrapperDriver) -> None:
    """There is nothing to accept before the first trial."""
    driver.prepare(example_common())
    with pytest.raises(RuntimeError):
        driver.accept()


def test_repeated_trials_do_not_advance_time(driver: WrapperDriver) -> None:
    """Every trial of an interval starts at the accepted time."""
    driver.prepare(example_common())
    for _ in range(3):
        driver.trial()
    assert driver.trial_starts() == pytest.approx([0.0, 0.0, 0.0])


def test_accept_advances_time_by_the_last_trial_and_resets_the_counters(driver: WrapperDriver) -> None:
    """Accept moves the model's clock one step on, and records the trials since the previous accept."""
    driver.prepare(example_common())
    for _ in range(3):
        driver.trial()
    driver.accept()
    assert driver.trial_solves() == 3.0
    driver.trial()
    driver.accept()
    assert driver.trial_solves() == 1.0
    driver.trial()
    assert driver.trial_starts() == pytest.approx([0.0, 0.0, 0.0, ONE_YEAR, 2 * ONE_YEAR])


def test_a_failed_trial_leaves_nothing_to_accept(driver: WrapperDriver) -> None:
    """After a trial fails, accept refuses, even when an earlier trial of the interval succeeded."""
    driver.prepare(example_common())
    driver.trial()
    driver.set_failing(True)
    with pytest.raises(TangoError):
        driver.trial()
    driver.set_failing(False)
    with pytest.raises(RuntimeError):
        driver.accept()


def test_the_output_directory_cannot_change_after_the_first_trial(
    driver: WrapperDriver,
    tmp_path: Path,
) -> None:
    """The model writes its files where it was told when it started; asking later is an error."""
    driver.prepare(example_common())
    driver.trial()
    with pytest.raises(RuntimeError):
        driver.set_output_dir(tmp_path / "late")
