# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The RevORC demo's own logic: the representative year, the comparison and the summary.

The demo itself needs RevORC's environment (``just demo-revorc``); these tests need neither.
"""

from __future__ import annotations

import pytest
from run_revorc_demo import (
    MONTHS,
    ZERO_CELSIUS_K,
    Evaluations,
    ambient_c,
    found_differences,
    representative_year,
    summary,
    timing_rows,
)

from tango_universal_connector.contract.surface_plant import (
    PlantMode,
    PlantResults,
    PlantSettings,
    PointResult,
)

ONE_STAGE_AMBIENT_C = (-11.9, 34.8)
"""RevORC's declared ambient range for the one-stage ORC (°C), as RevORCHP-SM 1.0.2 states it."""
ONE_STAGE_BRINE_INLET_C = (95.0, 115.0)
"""RevORC's declared brine inlet range for the ORC (°C)."""


def settings() -> PlantSettings:
    """Return a plant module's settings, as a session reports them."""
    return PlantSettings(
        model="RevORCHP-SM",
        model_version="1.0.2",
        unit="one module",
        modes=[PlantMode.POWER, PlantMode.OFF],
        required_inputs={PlantMode.POWER: [], PlantMode.OFF: []},
        validity={PlantMode.POWER: [], PlantMode.OFF: []},
    )


def results(power_w: float) -> PlantResults:
    """Return one point's results with ``power_w`` of net electric power."""
    return PlantResults(
        points=[
            PointResult(
                mode=PlantMode.POWER,
                net_electric_power=power_w,
                delivered_heat=0.0,
                unmet_heat=None,
                brine_outlet_temperature=343.15,
                brine_used_mass_rate=6.0,
                operating_status="active",
                within_validity=True,
                extrapolated=False,
                violations=[],
                warnings=[],
                flags={},
            ),
        ],
    )


def evaluations(power_w: float, seconds: list[float], server_seconds: float | None = None) -> Evaluations:
    """Return one way's evaluations of the one point."""
    return Evaluations(
        settings=settings(),
        results=results(power_w),
        evaluate_seconds=seconds,
        repeats_identical=True,
        server_seconds=server_seconds,
    )


def test_year_has_24_power_hours_for_each_month_inside_revorc_ranges() -> None:
    """The year is 288 ORC hours whose ambient and brine temperatures lie in RevORC's declared ranges."""
    points = representative_year().points
    ambient = [p.ambient_temperature - ZERO_CELSIUS_K for p in points if p.ambient_temperature is not None]
    brine = {
        p.brine_inlet_temperature - ZERO_CELSIUS_K for p in points if p.brine_inlet_temperature is not None
    }

    assert len(points) == len(ambient) == MONTHS * 24
    assert {point.mode for point in points} == {PlantMode.POWER}
    assert ONE_STAGE_AMBIENT_C[0] <= min(ambient) and max(ambient) <= ONE_STAGE_AMBIENT_C[1]
    assert len(brine) == 1
    assert ONE_STAGE_BRINE_INLET_C[0] <= min(brine) <= ONE_STAGE_BRINE_INLET_C[1]


def test_ambient_is_warmest_on_a_july_afternoon_and_coldest_on_a_january_night() -> None:
    """The ambient temperature follows the seasons and the day around RevORC's reference mean."""
    assert ambient_c(7, 15) == pytest.approx(9.7 + 9.0 + 4.0)
    assert ambient_c(1, 3) == pytest.approx(9.7 - 9.0 - 4.0)


def test_equal_ways_have_no_differences_and_the_summary_says_so() -> None:
    """Exactly equal results give no differences and a summary that states it."""
    direct, served = evaluations(90_000.0, [5.0]), evaluations(90_000.0, [5.1], server_seconds=5.0)

    found = found_differences(direct, served)

    assert found == []
    assert summary(direct, served, 1, found).startswith("The 1 results over HTTP equal those")


def test_a_result_that_differs_by_one_ulp_is_found() -> None:
    """The comparison is exact: the smallest change to a result is a difference."""
    direct = evaluations(90_000.0, [5.0])
    served = evaluations(90_000.000000000015, [5.1], server_seconds=5.0)

    found = found_differences(direct, served)

    assert found == ["results.points[0].net_electric_power: 90000.0 and 90000.00000000001"]
    assert "1 differences" in summary(direct, served, 1, found)


def test_time_between_the_processes_is_the_call_less_the_server_time() -> None:
    """Between the processes is each call's wall time less the server's own, per evaluation and per point."""
    direct, served = evaluations(1.0, [4.0, 4.0]), evaluations(1.0, [5.0, 5.2], server_seconds=10.0)

    rows = {name: (in_process, http) for name, in_process, http in timing_rows(direct, served, 100)}

    assert rows["Server's own time per evaluation (s)"] == ("", "5.000")
    assert rows["Between the processes per evaluation (s)"] == ("", "0.100 (2.0%)")
    assert rows["Between the processes per point (ms)"] == ("", "1.000")
