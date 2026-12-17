# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO-core's backend conformance tests, run against the stand-in loop behind the REST API.

The test functions are TANGO-core's own (``tests/unit/test_model_backend_conformance.py``),
imported unchanged. Only the ``make_case`` fixture is new: every case is a stand-in loop
behind the reference server, reached through ``HttpBackend``. Passing them shows that the
HTTP path keeps the same contract as a model in TANGO's own process.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
import test_model_backend_conformance as conformance
from served import ServedStandIn
from test_model_backend_conformance import BackendCase

test_describe_reports_the_model_settings_and_starts_nothing = (
    conformance.test_describe_reports_the_model_settings_and_starts_nothing
)
test_the_model_holds_the_conditions_it_was_given = (
    conformance.test_the_model_holds_the_conditions_it_was_given
)
test_the_same_inputs_give_the_same_result_whatever_came_before = (
    conformance.test_the_same_inputs_give_the_same_result_whatever_came_before
)
test_commit_keeps_the_last_trial = conformance.test_commit_keeps_the_last_trial
test_a_failed_trial_leaves_the_committed_state_unchanged = (
    conformance.test_a_failed_trial_leaves_the_committed_state_unchanged
)


@pytest.fixture
def make_case(served_stand_in: ServedStandIn) -> Callable[[], BackendCase]:
    """Return a factory of fresh cases: each one a new session on the reference server."""

    def new_case() -> BackendCase:
        backend = served_stand_in.backend()
        # Each case is described before the next one is made, so its session gets the next stand-in loop.
        model_index = len(served_stand_in.models)

        def started() -> bool:
            return backend.status().started

        def set_failing(failing: bool) -> None:
            served_stand_in.models[model_index].fail = failing

        return BackendCase(backend=backend, started=started, set_failing=set_failing)

    return new_case
