# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Every ``ModelBackend`` keeps the same contract: these tests run against each backend with pytest parameters.

The stand-in loop keeps state across steps; RAFT runs on ``FakeRaftModel``
(see ``tests/conftest.py``). A later HTTP backend joins the parameters and
must pass the same tests.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from external_model_examples import (
    INJECTION_MASS_RATE,
    INJECTION_TEMPERATURE,
    ONE_YEAR,
    PRODUCTION_PRESSURE,
    example_geometry,
    example_settings,
    example_trial_inputs,
    initial_rock_temperature,
)
from fake_raft_model import FakeRaftModel

from tango_core.core.errors import TangoError

if TYPE_CHECKING:
    from tango_core.external.model_wrapper import ModelBackend
    from tango_module_sdk.contract.subsurface_loop import (
        LoopGeometry,
        LoopSettings,
        LoopTrialInputs,
        LoopTrialResult,
    )

    LoopBackend = ModelBackend[LoopGeometry, LoopSettings, LoopTrialInputs, LoopTrialResult]


@dataclass
class BackendCase:
    """One backend under test, with what the tests need to observe and steer it."""

    backend: LoopBackend
    """The backend under test."""
    started: Callable[[], bool]
    """Whether this backend has started its model."""
    set_failing: Callable[[bool], None]
    """Make every following trial fail (``True``), or succeed again (``False``)."""


def stand_in_case() -> BackendCase:
    """Return a fresh stand-in loop at the example site."""
    from stand_in_loop import StandInBackend  # noqa: PLC0415

    backend = StandInBackend(example_settings(), initial_rock_temperature())

    def set_failing(failing: bool) -> None:
        backend.fail = failing

    return BackendCase(backend=backend, started=lambda: backend.started, set_failing=set_failing)


def raft_case(raft_template: Path) -> BackendCase:
    """Return the RAFT module on ``FakeRaftModel``, reading the example template, as TANGO reaches it in process."""
    from tango_core.external.in_process import InProcessLoopBackend  # noqa: PLC0415
    from tango_raft_module.module import (
        RAFT,  # noqa: PLC0415 -- the fake_raft fixture checked it is installed
    )

    models_before = len(FakeRaftModel.instances)
    backend = InProcessLoopBackend.from_module(RAFT, raft_template)

    def set_failing(failing: bool) -> None:
        FakeRaftModel.fail = failing

    return BackendCase(
        backend=backend,
        started=lambda: len(FakeRaftModel.instances) > models_before,
        set_failing=set_failing,
    )


@pytest.fixture(params=["stand_in", "raft"])
def make_case(
    request: pytest.FixtureRequest,
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
) -> Callable[[], BackendCase]:
    """Return a factory of fresh cases of one backend; every test runs once per backend."""
    if request.param == "stand_in":
        return stand_in_case
    return lambda: raft_case(raft_template)


def started(case: BackendCase, run_dir: Path) -> LoopBackend:
    """Describe the example loop to the case's backend, start it in ``run_dir``, and return the backend."""
    run_dir.mkdir()
    case.backend.describe(example_geometry())
    case.backend.start(run_dir, None)
    return case.backend


def assert_same_settings(actual: LoopSettings, expected: LoopSettings) -> None:
    """Assert two loop settings agree: names exactly, numbers up to float noise."""
    assert actual.fluid == expected.fluid
    for name in (
        "rock_density",
        "rock_specific_heat",
        "rock_thermal_conductivity",
        "surface_temperature",
        "thermal_gradient",
    ):
        assert getattr(actual, name) == pytest.approx(getattr(expected, name)), name
    assert actual.segment_lengths == pytest.approx(expected.segment_lengths)
    assert actual.injection_wellhead_conditions == expected.injection_wellhead_conditions
    assert actual.production_wellhead_conditions == expected.production_wellhead_conditions


def test_describe_reports_the_model_settings_and_starts_nothing(make_case: Callable[[], BackendCase]) -> None:
    """At build time a backend reports what its model is set up for, without starting it."""
    case = make_case()
    settings = case.backend.describe(example_geometry())
    assert_same_settings(settings, example_settings())
    assert not case.started()


def test_the_model_holds_the_conditions_it_was_given(
    make_case: Callable[[], BackendCase],
    tmp_path: Path,
) -> None:
    """The injection mass rate and temperature, and the production pressure, come back as they were sent."""
    backend = started(make_case(), tmp_path / "run")
    result = backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    assert result.injection_wellhead.mass_rate == pytest.approx(INJECTION_MASS_RATE)
    assert result.injection_wellhead.temperature == pytest.approx(INJECTION_TEMPERATURE)
    assert result.production_wellhead.pressure == pytest.approx(PRODUCTION_PRESSURE)
    assert result.production_wellhead.mass_rate == pytest.approx(INJECTION_MASS_RATE)


def test_the_same_inputs_give_the_same_result_whatever_came_before(
    make_case: Callable[[], BackendCase],
    tmp_path: Path,
) -> None:
    """Every trial starts from the committed state, so a trial in between leaves no trace."""
    backend = started(make_case(), tmp_path / "run")
    first = backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    backend.trial(0.0, ONE_YEAR, example_trial_inputs(temperature=350.0))
    again = backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    # The same computation from the same state: bit for bit the same, so exact equality.
    assert again == first


def test_commit_keeps_the_last_trial(make_case: Callable[[], BackendCase], tmp_path: Path) -> None:
    """After two trials, a commit keeps the second: the next step continues from it."""
    committed_after_two = started(make_case(), tmp_path / "two")
    committed_after_two.trial(0.0, ONE_YEAR, example_trial_inputs())
    committed_after_two.trial(0.0, ONE_YEAR, example_trial_inputs(temperature=350.0))
    committed_after_two.commit()

    committed_after_one = started(make_case(), tmp_path / "one")
    committed_after_one.trial(0.0, ONE_YEAR, example_trial_inputs(temperature=350.0))
    committed_after_one.commit()

    next_step = example_trial_inputs()
    assert committed_after_two.trial(ONE_YEAR, 2 * ONE_YEAR, next_step) == committed_after_one.trial(
        ONE_YEAR,
        2 * ONE_YEAR,
        next_step,
    )


def test_a_failed_trial_leaves_the_committed_state_unchanged(
    make_case: Callable[[], BackendCase],
    tmp_path: Path,
) -> None:
    """A trial that fails raises a TANGO error, and the next trial runs as if it had not happened."""
    case = make_case()
    backend = started(case, tmp_path / "run")
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    backend.commit()
    expected = backend.trial(ONE_YEAR, 2 * ONE_YEAR, example_trial_inputs())

    case.set_failing(True)
    with pytest.raises(TangoError):
        backend.trial(ONE_YEAR, 2 * ONE_YEAR, example_trial_inputs())
    case.set_failing(False)

    assert backend.trial(ONE_YEAR, 2 * ONE_YEAR, example_trial_inputs()) == expected
