# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Tests for ``sim_config.mass_rate``: a constant rate or a schedule (``tango_core.core.mass_rate``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pydantic
import pytest
import yaml

from tango_core.components.reservoir.lumped import LumpedReservoir
from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.errors import ConfigError
from tango_core.core.mass_rate import ConstantMassRate, MassRateSchedule, MassRateScheme
from tango_core.workflows.workflow import Workflow

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
_YEARS = 4


def _schedule(times: list[float], values: list[float]) -> MassRateSchedule:
    return MassRateSchedule(scheme=MassRateScheme.SCHEDULE, times=times, values=values)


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


def test_the_gringarten_reservoir_refuses_a_changing_schedule() -> None:
    """Gringarten's heat model holds for a constant flow only, so an EGS template refuses a changing schedule."""
    config: dict[str, Any] = yaml.safe_load((_TEMPLATES / "EGS_direct_heat.yml").read_text(encoding="utf-8"))
    config["sim_config"]["mass_rate"] = {
        "scheme": "schedule",
        "times": [0.0, YEAR_TO_SECOND],
        "values": [40.0, 60.0],
    }
    with pytest.raises(ConfigError, match="reservoir"):
        Workflow(config)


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
