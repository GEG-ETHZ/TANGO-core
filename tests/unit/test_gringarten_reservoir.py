# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Tests for the Gringarten et al. (1975) fractured reservoir (``components/reservoir/gringarten.py``).

The inversion is checked against the two closed-form limits of the model
(an isolated fracture and closely spaced fractures) and against the exact
total heat the rock holds; the component against the same heat balance, the
superposition of injection-temperature changes, and the convergence-loop
restore that the superposition series depends on; the pressure drop against
the cubic law.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.special import erfc  # type: ignore[import-untyped]

from tango_core.components.reservoir.gringarten import (
    GringartenReservoir,
    integrated_drawdown,
)
from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.errors import ConfigError
from tango_core.core.fluid_state import COOLPROP_BACKEND, FluidState
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import TimeStep

_COMMON_FIELDS: dict[str, float | str] = {
    "fluid_name": "water",
    "rock_density": 2700.0,
    "rock_cp": 1000.0,
    "rock_k": 3.0,
    "thermal_gradient": 0.035,
    "surface_temperature": 288.0,
    "surface_pressure": 101325.0,
}

_RESERVOIR_FIELDS: dict[str, float | int | str] = {
    "reservoir_depth": 5000.0,
    "fracture_height": 300.0,
    "fracture_aperture": 1e-3,
    "hydro_static_pressure": 50e6,
    "over_pressure_percentage": 10.0,
    "well_pattern": "DOUBLET",
    "well_spacing": 707.0,
    "fracture_count": 10,
    "fracture_spacing": 10.0,
}

_INLET_P = 5.1e7
"""Inlet pressure for every test solve (Pa)."""
_MASS_RATE = 50.0
"""Mass rate for every test solve (kg/s)."""


def _reservoir(**overrides: float | int | str) -> GringartenReservoir:
    fields = {**_RESERVOIR_FIELDS, **overrides}
    return GringartenReservoir.from_dict(
        dict(component_idx=1, prev=0, next=2, common=dict(_COMMON_FIELDS), **fields),
    )


def _inlet_at(T: float) -> Stream:
    h = FluidState.with_PT(str(_COMMON_FIELDS["fluid_name"]), _INLET_P, T, COOLPROP_BACKEND).H
    return Stream.fresh(h=h, P=_INLET_P, mass_rate=_MASS_RATE)


def _year(index: int) -> TimeStep:
    return TimeStep(index=index, t_start=index * YEAR_TO_SECOND, dt=YEAR_TO_SECOND)


def _run(res: GringartenReservoir, inlet_temperatures: list[float]) -> list[float]:
    """Solve one year per inlet temperature, recording each; return the outlet temperatures (K)."""
    for i, T in enumerate(inlet_temperatures):
        if i > 0:
            res.mark_all_stale()
        res.solve(_inlet_at(T), _year(i))
        res.record(i)
    return list(res.history.T_outlet)


# ---------------------------------------------------------------------------
# The unit response
# ---------------------------------------------------------------------------


def test_isolated_fracture_matches_closed_form() -> None:
    """Widely spaced fractures reduce to the single-fracture solution, ∫ erfc(1 / (2√t)) dt."""
    t = np.logspace(-3, 3, 40)
    closed_form = (t + 0.5) * erfc(1.0 / (2.0 * np.sqrt(t))) - np.sqrt(t / math.pi) * np.exp(-1.0 / (4.0 * t))
    assert integrated_drawdown(t, 1e4) == pytest.approx(closed_form, abs=1e-7 * t.max(), rel=1e-6)


def test_closely_spaced_fractures_sweep_like_a_front() -> None:
    """As x_ED → 0 the rock between fractures equilibrates at once: T_WD steps from 0 to 1 at t_D = x_ED."""
    x_ed = 0.005
    t = np.array([0.001, 0.003, 0.02, 0.1, 1.0])
    assert integrated_drawdown(t, x_ed) == pytest.approx(np.maximum(t - x_ed, 0.0), abs=2e-4)


@pytest.mark.parametrize("x_ed", [0.02, 0.3, 2.0])
def test_total_heat_extracted_equals_heat_in_the_rock(x_ed: float) -> None:
    """∫₀^∞ (1 − T_WD) dt_D = x_ED: all the heat between the fractures, and no more, is extracted.

    The inversion's error grows with t_D (~3e-8 · t_D), so the tolerance is set from the late time used.
    """
    late = 20.0 * max(x_ed, 1.0) ** 2
    remaining = late - integrated_drawdown(np.array([late]), x_ed)[0]
    assert remaining == pytest.approx(x_ed, abs=1e-7 * late)


def test_integrated_drawdown_is_zero_at_zero_time() -> None:
    """No time, no heat extracted: the integral is exactly zero, not inversion noise."""
    assert integrated_drawdown(np.array([0.0, 0.0]), 0.5).tolist() == [0.0, 0.0]


# ---------------------------------------------------------------------------
# Superposition
# ---------------------------------------------------------------------------


def test_superposition_is_linear_in_the_deficits() -> None:
    """Two deficit histories superpose to the drawdown of their sum."""
    starts = np.arange(6) * YEAR_TO_SECOND
    first = np.array([100.0, 100.0, 100.0, 80.0, 80.0, 80.0])
    second = np.array([0.0, 0.0, 20.0, 20.0, 50.0, 50.0])
    step = _year(5)

    def drawdown(deficits: np.ndarray) -> float:
        return GringartenReservoir._step_averaged_drawdown(starts, deficits, step, 3e9, 0.1)  # noqa: SLF001

    assert drawdown(first + second) == pytest.approx(drawdown(first) + drawdown(second), rel=1e-12)


def test_constant_injection_is_a_single_unit_response() -> None:
    """With a constant injection temperature the superposition collapses to one response from t = 0."""
    starts = np.arange(4) * YEAR_TO_SECOND
    deficits = np.full(4, 90.0)
    step, time_scale, x_ed = _year(3), 3e9, 0.1
    got = GringartenReservoir._step_averaged_drawdown(starts, deficits, step, time_scale, x_ed)  # noqa: SLF001
    ends = integrated_drawdown(np.array([step.t_end, step.t_start]) / time_scale, x_ed)
    assert got == pytest.approx(90.0 * (ends[0] - ends[1]) * time_scale / step.dt, rel=1e-12)


# ---------------------------------------------------------------------------
# The component
# ---------------------------------------------------------------------------


def test_extracted_heat_converges_to_heat_in_the_rock() -> None:
    """Over a long run at constant injection, the fluid takes out the rock's heat between T_R and T_inj."""
    res = _reservoir()
    T_inj = 350.0
    years = 120
    outlet = _run(res, [T_inj] * years)

    cp_w = res.history.cp_fluid[0]
    extracted = sum(_MASS_RATE * cp_w * (T_out - T_inj) * YEAR_TO_SECOND for T_out in outlet)
    heat_in_rock = (
        res.fracture_count
        * res.fracture_spacing
        * res.fracture_face_area
        * float(_COMMON_FIELDS["rock_density"])
        * float(_COMMON_FIELDS["rock_cp"])
        * (res.T_initial - T_inj)
    )
    assert extracted == pytest.approx(heat_in_rock, rel=1e-3)
    assert outlet[0] > outlet[-1]
    # Bounded by the injection and rock temperatures, to within the inversion's accuracy (~3e-8 · t_D of the deficit).
    assert all(T_inj - 1e-4 <= T <= res.T_initial + 1e-4 for T in outlet)


def test_more_fractures_cool_more_slowly() -> None:
    """Splitting the same flow over more fractures (more area, more rock) keeps the outlet hotter."""
    few = _run(_reservoir(fracture_count=5), [350.0] * 15)
    many = _run(_reservoir(fracture_count=20), [350.0] * 15)
    assert many[-1] > few[-1]


def test_cold_slug_arrives_late_then_the_outlet_recovers() -> None:
    """Five cold years, then injection at the rock temperature: the cold slug still reaches the producer, then passes.

    With closely spaced fractures heat moves as a front reaching the producer
    near t_D = x_ED (~9 years here), so the outlet is coldest after the
    injection has already warmed, and recovers once the slug has gone by.
    """
    res = _reservoir()
    T_rock = res.T_initial
    outlet = _run(res, [350.0] * 5 + [T_rock] * 25)
    coldest = int(np.argmin(outlet))
    assert coldest > 5
    assert outlet[coldest] < outlet[-1] < T_rock


def test_restored_resolve_does_not_extend_the_series_twice() -> None:
    """A convergence-loop re-solve starts from the restored series, so each step appears once."""
    res = _reservoir()
    _run(res, [350.0])
    snapshot = res.snapshot_convergence_state()

    for guess in (340.0, 345.0, 345.0):
        res.restore_convergence_state(snapshot)
        res.mark_all_stale()
        res.solve(_inlet_at(guess), _year(1))

    assert res.state.injection_step_starts.get_fresh() == (0.0, YEAR_TO_SECOND)
    assert res.state.injection_temperature_deficits.get_fresh()[-1] == pytest.approx(
        res.T_initial - res.state.T_inlet.get_fresh(),
    )


def test_roundtrip_keeps_the_superposition_series() -> None:
    """``model_dump`` → ``from_dict`` carries the series, so a reloaded run continues the same history."""
    res = _reservoir()
    _run(res, [350.0, 345.0, 340.0])
    reloaded = GringartenReservoir.from_dict(res.model_dump(), skip_init=True)
    assert reloaded.state.injection_step_starts.get_fresh() == res.state.injection_step_starts.get_fresh()
    assert (
        reloaded.state.injection_temperature_deficits.get_fresh()
        == res.state.injection_temperature_deficits.get_fresh()
    )


def test_reset_cumulative_clears_the_series() -> None:
    """``reset_cumulative`` empties the superposition series, so a re-run starts from undepleted rock."""
    res = _reservoir()
    _run(res, [350.0, 345.0])
    res.state.reset_cumulative()
    assert res.state.injection_step_starts.get_fresh() == ()
    assert res.state.injection_temperature_deficits.get_fresh() == ()


# ---------------------------------------------------------------------------
# Pressure
# ---------------------------------------------------------------------------


def test_pressure_drop_follows_the_cubic_law() -> None:
    """ΔP = 12 μ L ṁ / (ρ N w³ H): the fractures carry the flow in parallel, each as an open slot."""
    res = _reservoir()
    _run(res, [350.0])
    s = res.state
    mu, rho = s.mu.get_fresh(), s.rho.get_fresh()
    expected = 12.0 * mu * 707.0 * _MASS_RATE / (rho * 10 * (1e-3) ** 3 * 300.0)
    assert s.delta_p_darcy.get_fresh() == pytest.approx(expected, rel=1e-12)
    assert s.P_outlet.get_fresh() == pytest.approx(_INLET_P - expected, rel=1e-12)


def test_halving_the_aperture_raises_the_pressure_drop_eightfold() -> None:
    """The aperture enters cubed."""
    wide, narrow = _reservoir(), _reservoir(fracture_aperture=0.5e-3)
    _run(wide, [350.0])
    _run(narrow, [350.0])
    ratio = narrow.state.delta_p_darcy.get_fresh() / wide.state.delta_p_darcy.get_fresh()
    assert ratio == pytest.approx(8.0, rel=1e-12)


def test_fracking_threshold_is_the_rate_that_uses_up_the_allowed_over_pressure() -> None:
    """At the threshold rate the cubic-law pressure drop equals the allowed over-pressure; the wellbore does not enter."""
    res = _reservoir()
    mu, rho = 2e-4, 950.0
    threshold = res.fracking_flow_threshold(wellbore_diameter=0.2, mu=mu, rho=rho)
    assert threshold * res._impedance(mu, rho) == pytest.approx(5e6, rel=1e-12)  # noqa: SLF001  # 10 % of 50 MPa
    assert res.fracking_flow_threshold(wellbore_diameter=0.4, mu=mu, rho=rho) == threshold


@pytest.mark.parametrize("pattern", ["5SPOT", "INVERTED_5SPOT"])
def test_rejects_patterns_other_than_doublet(pattern: str) -> None:
    """Fractures run from one injector to one producer, so only a doublet fits the model."""
    with pytest.raises(ConfigError, match="DOUBLET"):
        _reservoir(well_pattern=pattern)
