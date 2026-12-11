# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Tests for ``sim_config.mass_rate``: a constant rate, a schedule or a polynomial (``tango_core.core.mass_rate``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pydantic
import pytest
import yaml

from tango_core.components.reservoir.lumped import LumpedReservoir
from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.errors import ConfigError, MassRateError
from tango_core.core.mass_rate import ConstantMassRate, MassRatePolynomial, MassRateSchedule, MassRateScheme
from tango_core.pymoo_api import INFEASIBLE_DESIGN_EXCEPTIONS
from tango_core.workflows.workflow import Workflow

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
_YEARS = 4


def _schedule(times: list[float], values: list[float]) -> MassRateSchedule:
    return MassRateSchedule(scheme=MassRateScheme.SCHEDULE, times=times, values=values)


def _polynomial(coefficients: list[float], duration_years: float) -> dict[str, Any]:
    return {"scheme": "polynomial", "coefficients": coefficients, "duration": duration_years * YEAR_TO_SECOND}


def _config(mass_rate: Any = None) -> dict[str, Any]:
    config: dict[str, Any] = yaml.safe_load(
        (_TEMPLATES / "hydro_sf_electric.yml").read_text(encoding="utf-8"),
    )
    config["sim_config"]["num_tsteps"] = _YEARS
    config["sim_config"]["dt_years"] = 1.0
    if mass_rate is not None:
        config["sim_config"]["mass_rate"] = mass_rate
    return config


# ---------------------------------------------------------------------------
# The schemes
# ---------------------------------------------------------------------------


def test_a_constant_rate_is_the_same_over_any_interval() -> None:
    """A constant rate averages to itself."""
    rate = ConstantMassRate(value=50.0)
    assert rate.is_constant
    assert rate.mean_over(0.0, 1.0) == 50.0
    assert rate.mean_over(10.0, 1.0e9) == 50.0


def test_a_schedule_is_linear_between_its_points_and_flat_outside_them() -> None:
    """``at`` interpolates linearly and holds the end values beyond the given times."""
    rate = _schedule([10.0, 20.0, 40.0], [100.0, 200.0, 100.0])
    assert rate.at(0.0) == 100.0
    assert rate.at(15.0) == pytest.approx(150.0)
    assert rate.at(30.0) == pytest.approx(150.0)
    assert rate.at(50.0) == 100.0


def test_the_mean_over_an_interval_is_the_exact_time_average() -> None:
    """Across breakpoints and the flat extensions, ``mean_over`` integrates the piecewise-linear rate exactly."""
    rate = _schedule([10.0, 20.0, 40.0], [100.0, 200.0, 100.0])
    # 0-10 flat at 100 (1000), 10-20 ramp 100->200 (1500), 20-30 ramp 200->150 (1750).
    assert rate.mean_over(0.0, 30.0) == pytest.approx((1000.0 + 1500.0 + 1750.0) / 30.0)
    assert rate.mean_over(12.0, 14.0) == pytest.approx(rate.at(13.0))
    assert rate.mean_over(50.0, 60.0) == 100.0


def test_a_schedule_of_equal_values_is_constant() -> None:
    """A schedule whose values are all the same never changes the rate."""
    assert _schedule([0.0, 10.0], [80.0, 80.0]).is_constant
    assert not _schedule([0.0, 10.0], [80.0, 90.0]).is_constant


@pytest.mark.parametrize(
    ("times", "values", "match"),
    [
        ([0.0, 10.0], [80.0], "one value per time"),
        ([0.0, 10.0, 10.0], [80.0, 90.0, 95.0], "strictly increase"),
        ([10.0, 0.0], [80.0, 90.0], "strictly increase"),
        ([0.0, 10.0], [80.0, -1.0], "greater than 0"),
    ],
)
def test_a_malformed_schedule_is_rejected(times: list[float], values: list[float], match: str) -> None:
    """Mismatched lengths, times that don't increase, and rates that aren't positive are config errors."""
    with pytest.raises(pydantic.ValidationError, match=match):
        _schedule(times, values)


# ---------------------------------------------------------------------------
# In a run
# ---------------------------------------------------------------------------


def test_a_bare_number_is_a_constant_rate_and_dumps_back_as_the_number() -> None:
    """``mass_rate: 149.0`` reads as a constant scheme and ``to_dict`` writes it as it was written."""
    wf = Workflow(_config(149.0))
    assert wf._sim_config.mass_rate == ConstantMassRate(value=149.0)
    assert wf.to_dict()["sim_config"]["mass_rate"] == 149.0


def test_each_interval_runs_at_the_schedules_average_over_it() -> None:
    """A ramp from 40 to 60 kg/s over two years, then flat, gives yearly rates of 45, 55, 60 and 60 kg/s."""
    schedule = {"scheme": "schedule", "times": [0.0, 2 * YEAR_TO_SECOND], "values": [40.0, 60.0]}
    wf = Workflow(_config(schedule))
    wf.run()

    for name in ("injection_well", "reservoir"):
        assert wf._orchestrator.components[name].history.mass_rate == pytest.approx([45.0, 55.0, 60.0, 60.0])


def test_a_flat_schedule_runs_the_same_as_the_number() -> None:
    """A schedule holding one value is the same run as that value given as a number."""
    constant = Workflow(_config(60.0))
    constant.run()
    flat = Workflow(_config({"scheme": "schedule", "times": [0.0, YEAR_TO_SECOND], "values": [60.0, 60.0]}))
    flat.run()

    assert flat.to_dict()["economic"]["state"]["LCOE"] == constant.to_dict()["economic"]["state"]["LCOE"]


def test_a_schedule_round_trips_through_to_dict_and_yaml() -> None:
    """A dumped schedule is plain YAML and builds the same schedule again."""
    schedule = {"scheme": "schedule", "times": [0.0, YEAR_TO_SECOND], "values": [40.0, 60.0]}
    dumped = Workflow(_config(schedule)).to_dict()
    reloaded = Workflow(yaml.safe_load(yaml.safe_dump(dumped)))
    assert reloaded._sim_config.mass_rate == _schedule([0.0, YEAR_TO_SECOND], [40.0, 60.0])


def test_a_component_needing_a_constant_rate_refuses_a_changing_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """A changing schedule is a config error when a component's model needs a constant rate; a flat one is not."""
    monkeypatch.setattr(LumpedReservoir, "requires_constant_mass_rate", True)
    with pytest.raises(ConfigError, match="reservoir"):
        Workflow(_config({"scheme": "schedule", "times": [0.0, YEAR_TO_SECOND], "values": [40.0, 60.0]}))
    Workflow(_config({"scheme": "schedule", "times": [0.0, YEAR_TO_SECOND], "values": [60.0, 60.0]}))
    Workflow(_config(60.0))


@pytest.mark.parametrize(
    "mass_rate",
    [60.0, {"scheme": "schedule", "times": [0.0, 1.0], "values": [40.0, 60.0]}],
)
def test_a_mass_rate_without_injection_mode_is_refused(mass_rate: Any) -> None:
    """Without ``injection_mode`` nothing sets the circuit's flow, so a rate or schedule given there is a config error."""
    config = _config(mass_rate)
    del config["sim_config"]["injection_mode"]
    with pytest.raises(ConfigError, match="mass_rate is given but injection_mode is not"):
        Workflow(config)


# ---------------------------------------------------------------------------
# The polynomial scheme
# ---------------------------------------------------------------------------


def test_a_polynomial_is_in_normalized_time_and_holds_after_its_duration() -> None:
    """``40 + 20 τ`` over two years: 40 at the start, 60 at two years and after, exact yearly averages."""
    rate = MassRatePolynomial.model_validate(_polynomial([40.0, 20.0], 2.0))
    assert rate.at(0.0) == 40.0
    assert rate.at(YEAR_TO_SECOND) == pytest.approx(50.0)
    assert rate.at(5 * YEAR_TO_SECOND) == pytest.approx(60.0)
    yearly = [rate.mean_over(i * YEAR_TO_SECOND, (i + 1) * YEAR_TO_SECOND) for i in range(4)]
    assert yearly == pytest.approx([45.0, 55.0, 60.0, 60.0])
    # An interval spanning the end of the duration: one year at a mean of 55, one held at 60.
    assert rate.mean_over(YEAR_TO_SECOND, 3 * YEAR_TO_SECOND) == pytest.approx(57.5)


def test_a_quadratic_polynomial_averages_exactly() -> None:
    """The mean of ``τ²`` over [0, 1] is 1/3, exactly, from the antiderivative."""
    rate = MassRatePolynomial.model_validate(_polynomial([0.0, 0.0, 30.0], 1.0))
    assert rate.mean_over(0.0, YEAR_TO_SECOND) == pytest.approx(10.0)
    assert not rate.is_constant


def test_a_polynomial_runs_at_its_yearly_averages() -> None:
    """Each sync interval of a run takes the polynomial's average over it."""
    wf = Workflow(_config(_polynomial([40.0, 20.0], 2.0)))
    wf.run()
    assert wf._orchestrator.components["reservoir"].history.mass_rate == pytest.approx(
        [45.0, 55.0, 60.0, 60.0],
    )


def test_a_constant_polynomial_runs_the_same_as_the_number() -> None:
    """Coefficients ``[60, 0, 0]`` are a constant rate: the same LCOE as ``mass_rate: 60.0``."""
    constant = Workflow(_config(60.0))
    constant.run()
    polynomial = Workflow(_config(_polynomial([60.0, 0.0, 0.0], 10.0)))
    assert polynomial._sim_config.mass_rate is not None
    assert polynomial._sim_config.mass_rate.is_constant
    polynomial.run()
    assert polynomial.to_dict()["economic"]["state"]["LCOE"] == pytest.approx(
        constant.to_dict()["economic"]["state"]["LCOE"],
        rel=1e-12,
    )


def test_a_polynomial_round_trips_through_to_dict_and_yaml() -> None:
    """A dumped polynomial is plain YAML and builds the same polynomial again."""
    dumped = Workflow(_config(_polynomial([40.0, 20.0], 2.0))).to_dict()
    reloaded = Workflow(yaml.safe_load(yaml.safe_dump(dumped)))
    assert reloaded._sim_config.mass_rate == MassRatePolynomial.model_validate(_polynomial([40.0, 20.0], 2.0))


def test_a_polynomial_dipping_below_zero_fails_the_run_as_an_infeasible_design() -> None:
    """``10 − 40 τ + 40 τ²`` is 10 at both ends, but 0 at τ = ½: not positive, so the design is infeasible."""
    with pytest.raises(MassRateError, match=r"falls to 0 kg/s at 2 years"):
        Workflow(_config(_polynomial([10.0, -40.0, 40.0], 4.0)))
    with pytest.raises(MassRateError, match=r"falls to -10 kg/s"):
        Workflow(_config(_polynomial([10.0, -80.0, 80.0], 4.0)))
    assert not issubclass(MassRateError, ConfigError)
    assert MassRateError in INFEASIBLE_DESIGN_EXCEPTIONS


def test_only_the_run_counts_for_the_minimum() -> None:
    """A dip after the run ends does not matter; one past ``duration`` cannot happen, the rate is held."""
    # 40 − 60 τ reaches 0 at τ = 2/3, i.e. year 6 of a 9-year duration; the run is 4 years.
    Workflow(_config(_polynomial([40.0, -60.0], 9.0)))
    rate = MassRatePolynomial.model_validate(_polynomial([40.0, -60.0], 9.0))
    assert rate.minimum_over(4 * YEAR_TO_SECOND) == pytest.approx((4 * YEAR_TO_SECOND, 40.0 - 60.0 * 4 / 9))


def test_a_changing_polynomial_is_refused_where_a_constant_rate_is_needed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A component needing a constant rate refuses a changing polynomial and accepts a constant one."""
    monkeypatch.setattr(LumpedReservoir, "requires_constant_mass_rate", True)
    with pytest.raises(ConfigError, match="reservoir"):
        Workflow(_config(_polynomial([40.0, 20.0], 2.0)))
    Workflow(_config(_polynomial([60.0, 0.0], 2.0)))
