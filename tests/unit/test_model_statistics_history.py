# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A loop model's own statistics, recorded by the model's names with the model's units."""

from __future__ import annotations

import math

from tango_core.external.loop_wrapper import ModelStatisticsHistory
from tango_module_sdk.contract.subsurface_loop import ModelStatistic

STEPS = ModelStatistic(value=12, unit="-")
SECONDS = ModelStatistic(value=0.5, unit="s")


def test_each_statistic_is_recorded_under_its_name_with_its_unit() -> None:
    """Every timestep adds one value per name; the unit is the model's."""
    history = ModelStatisticsHistory()

    history.record({"accepted_steps": STEPS, "solver_seconds": SECONDS})
    history.record({"accepted_steps": STEPS, "solver_seconds": SECONDS})

    assert history.values == {"accepted_steps": [12.0, 12.0], "solver_seconds": [0.5, 0.5]}
    assert history.units == {"accepted_steps": "-", "solver_seconds": "s"}


def test_a_statistic_missing_from_a_timestep_is_nan_there() -> None:
    """Every name keeps one value per timestep, so its column lines up with the timesteps."""
    history = ModelStatisticsHistory()

    history.record({"accepted_steps": STEPS})
    history.record({"solver_seconds": SECONDS})

    assert history.values["accepted_steps"][0] == 12.0
    assert math.isnan(history.values["accepted_steps"][1])
    assert math.isnan(history.values["solver_seconds"][0])
    assert history.values["solver_seconds"][1] == 0.5
