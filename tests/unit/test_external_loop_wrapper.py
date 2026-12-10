# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``ExternalLoopWrapper`` checks and records any subsurface-loop model the same way, RAFT or not.

The tests wrap ``StandInBackend``, a loop model with no well profile, so they
also show what TANGO records for a model that reports less than RAFT.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

import pytest
from external_model_examples import (
    INJECTION_MASS_RATE,
    INJECTION_PRESSURE_GUESS,
    INJECTION_TEMPERATURE,
    ONE_YEAR,
    PRODUCTION_PRESSURE,
    example_common,
    example_geometry,
    example_settings,
    initial_rock_temperature,
)
from pydantic import PrivateAttr
from stand_in_loop import StandInBackend

from tango_core.core.errors import ConfigError
from tango_core.core.fluid_state import FluidState
from tango_core.core.stream import Stream
from tango_core.external.loop_wrapper import ExternalLoopResult, ExternalLoopWrapper
from tango_module_sdk.contract.subsurface_loop import LoopSettings, LoopTrialDiagnostics, ModelStatistic

STEPS = ModelStatistic(value=7, unit="-")
"""A statistic the stand-in reports: a count."""


class ReportingStandIn(StandInBackend):
    """The stand-in loop, reporting the same diagnostics after every trial."""

    def __init__(self, diagnostics: LoopTrialDiagnostics, settings: LoopSettings | None = None) -> None:
        """Report ``diagnostics``, and ``settings`` (the example's by default) when described."""
        super().__init__(settings or example_settings(), initial_rock_temperature())
        self.reported = diagnostics
        """What ``diagnostics`` returns."""

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Return the diagnostics this stand-in was given."""
        return self.reported


class StandInLoopWrapper(ExternalLoopWrapper):
    """TANGO's side of the stand-in loop: only what a loop model's wrapper has to name."""

    model_name: ClassVar[str] = "stand-in loop"
    output_name: ClassVar[str] = "stand_in"
    mass_rate_rel_tol: ClassVar[float] = 1e-9
    setting_names: ClassVar[Mapping[str, str]] = {"rock_density": "rock.rho"}

    # The backend the tests hand in (see ``around``).
    _stand_in: ReportingStandIn | None = PrivateAttr(default=None)

    @classmethod
    def around(cls, backend: ReportingStandIn) -> StandInLoopWrapper:
        """Return a wrapper that reaches ``backend``."""
        wrapper = cls()
        wrapper._stand_in = backend
        return wrapper

    def _backend(self) -> ReportingStandIn:
        """Return the backend handed in by ``around``."""
        if self._stand_in is None:
            raise RuntimeError(
                "StandInLoopWrapper has no backend; build it with StandInLoopWrapper.around().",
            )
        return self._stand_in


def injection_stream() -> Stream:
    """Return the example's injection stream: its mass rate and temperature, at the injection pressure guess."""
    common = example_common()
    enthalpy = FluidState.with_PT(
        common.fluid_name,
        INJECTION_PRESSURE_GUESS,
        INJECTION_TEMPERATURE,
        common.coolprop_backend,
    ).H
    return Stream.fresh(h=enthalpy, P=INJECTION_PRESSURE_GUESS, mass_rate=INJECTION_MASS_RATE)


def one_accepted_step(wrapper: StandInLoopWrapper) -> ExternalLoopResult:
    """Prepare ``wrapper``, run and accept one one-year trial, and record it; return the trial's result."""
    wrapper.prepare(example_common(), example_geometry())
    result = wrapper.solve(injection_stream(), ONE_YEAR, PRODUCTION_PRESSURE)
    wrapper.accept()
    wrapper.history.record(wrapper.state)
    return result


def test_a_model_without_a_well_profile_records_its_wellheads_and_no_nodes() -> None:
    """A model that reports no profile and no statistics still has both wellheads recorded."""
    wrapper = StandInLoopWrapper.around(ReportingStandIn(LoopTrialDiagnostics()))

    result = one_accepted_step(wrapper)

    history = wrapper.history
    assert history.T_outlet == pytest.approx([result.T_outlet])
    assert history.P_inlet == pytest.approx([result.P_inlet])
    assert history.mass_rate_outlet == pytest.approx([INJECTION_MASS_RATE])
    assert history.s_nodes == [[]]
    assert history.h_nodes == [[]]
    assert history.statistics.values == {}


def test_a_models_statistics_are_recorded_under_its_names_and_units() -> None:
    """Each statistic is recorded under the name and with the unit the model gave it."""
    wrapper = StandInLoopWrapper.around(
        ReportingStandIn(LoopTrialDiagnostics(statistics={"iterations": STEPS})),
    )

    one_accepted_step(wrapper)

    assert wrapper.history.statistics.values == {"iterations": pytest.approx([7.0])}
    assert wrapper.history.statistics.units == {"iterations": "-"}


def test_a_statistic_named_like_a_recorded_value_is_refused_and_leaves_nothing_to_accept() -> None:
    """A statistic that would take the column of one of TANGO's own records is a ConfigError."""
    wrapper = StandInLoopWrapper.around(ReportingStandIn(LoopTrialDiagnostics(statistics={"P_inlet": STEPS})))
    wrapper.prepare(example_common(), example_geometry())

    with pytest.raises(ConfigError, match="P_inlet"):
        wrapper.solve(injection_stream(), ONE_YEAR, PRODUCTION_PRESSURE)
    with pytest.raises(RuntimeError, match="no stand-in loop trial to accept"):
        wrapper.accept()


def test_settings_that_disagree_with_the_site_name_the_models_own_keys() -> None:
    """A model setting that disagrees with TANGO's site is a ConfigError naming the model's key for it."""
    settings = example_settings().model_copy(update={"rock_density": 2000.0})
    wrapper = StandInLoopWrapper.around(ReportingStandIn(LoopTrialDiagnostics(), settings))

    with pytest.raises(ConfigError, match=r"rock\.rho = 2000"):
        wrapper.prepare(example_common(), example_geometry())
