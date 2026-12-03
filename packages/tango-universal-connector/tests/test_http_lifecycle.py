# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO-core's wrapper lifecycle tests, with the stand-in wrapper reaching its model over HTTP.

The test functions are TANGO-core's own (``tests/unit/test_model_wrapper_lifecycle.py``),
imported unchanged. The driver wraps the same stand-in wrapper as there, with one change:
its backend is ``HttpBackend`` instead of the stand-in loop itself. Passing them shows that a
wrapper needs no change when its model moves into another process.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import test_model_wrapper_lifecycle as lifecycle
from external_model_examples import ONE_YEAR, example_geometry, example_trial_inputs
from served import ServedStandIn
from stand_in_loop import StandInBackend
from stand_in_wrapper import StandInWrapper

from tango_core.core.specs import Common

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


class StandInOverHttpDriver:
    """Drives the stand-in wrapper whose backend is ``HttpBackend`` to a reference server."""

    def __init__(self, served: ServedStandIn) -> None:
        """Build the stand-in wrapper around a new HTTP backend to ``served``."""
        self.served = served
        # StandInWrapper.around() is typed for the stand-in loop; any ModelBackend of the loop works.
        self.wrapper = StandInWrapper.around(served.backend())  # type: ignore[arg-type]

    def model(self) -> StandInBackend:
        """Return the stand-in loop behind this driver's session."""
        return self.served.models[-1]

    def prepare(self, common: Common) -> None:
        """Prepare the stand-in for the example loop, over HTTP."""
        self.wrapper.prepare(common, example_geometry())

    def trial(self) -> None:
        """Solve one year with the example inputs, over HTTP."""
        self.wrapper.mark_all_stale()
        self.wrapper.solve(example_trial_inputs(), ONE_YEAR)

    def accept(self) -> None:
        """Accept the last trial, over HTTP."""
        self.wrapper.accept()

    def set_output_dir(self, directory: Path) -> None:
        """Ask the wrapper to keep the model's files in ``directory``."""
        self.wrapper.set_output_dir(directory)

    def trial_solves(self) -> float:
        """Return the trial count in the stand-in wrapper's state."""
        return self.wrapper.state.trial_solves.get_fresh()

    def trial_starts(self) -> list[float]:
        """Return the start of every trial the served stand-in ran."""
        return list(self.model().trial_starts) if self.served.models else []

    def started(self) -> bool:
        """Return whether the served stand-in has started."""
        return bool(self.served.models) and self.model().started

    def set_failing(self, failing: bool) -> None:
        """Make the served stand-in fail every trial, or stop failing."""
        self.model().fail = failing


@pytest.fixture
def driver(served_stand_in: ServedStandIn) -> StandInOverHttpDriver:
    """Return a driver whose wrapper reaches its stand-in loop over HTTP."""
    return StandInOverHttpDriver(served_stand_in)
