# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Tests for the shut-in of a plant whose produced fluid has cooled too far (``SystemDirect.run``).

A plant is shut in only when an interval after the first solves, its net
output is negative (``check_operable`` raises one of ``SHUT_IN_ERRORS``),
and the produced fluid reaching the surface plant is cooler than in the
first interval; or when an interval after the first fails with a well's
fluid turning two-phase (``SHUT_IN_SOLVE_ERRORS``) once the produced
fluid has cooled. The run then stops there: the record keeps every interval
before it, the components are left in their last accepted state, and the
LCOE is an annuity over the years the plant operated. Every other
failure is raised.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml

from tango_core.components.economic.doublet import DoubletEconomicComponent
from tango_core.components.surface.graph import GraphSurface
from tango_core.components.well.base import WellComponent
from tango_core.core.constants import W_TO_KW, YEAR_TO_HOUR, YEAR_TO_SECOND
from tango_core.core.costs import CostItem, SizingBasis
from tango_core.core.errors import (
    FrackingViolationError,
    InvalidPowerStateError,
    NegativeNetPowerError,
    SaturationError,
)
from tango_core.orchestrators.system_direct import SystemDirect
from tango_core.workflows.workflow import Workflow

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
_YEARS = 4
# hydro_sf_electric.yml's produced fluid is cooler in year 3 (index 2) than in year 1.
_COOLED_YEAR = 2


def _workflow() -> Workflow:
    text = (_TEMPLATES / "hydro_sf_electric.yml").read_text(encoding="utf-8")
    config: dict[str, Any] = yaml.safe_load(text)
    config["sim_config"]["num_tsteps"] = _YEARS
    config["sim_config"]["dt_years"] = 1.0
    return Workflow(config)


def _negative_output_in_year(
    monkeypatch: pytest.MonkeyPatch,
    year: int,
    *,
    as_hot_as_year_one: bool = False,
) -> None:
    """Make the surface plant's net power negative from interval ``year`` on.

    With ``as_hot_as_year_one``, the produced fluid in that interval is
    also set back to its year-one temperature, so it has not cooled.
    """
    original = GraphSurface.check_operable

    def negative_from_year(self: GraphSurface) -> None:
        if len(self.history.net_power_W) >= year:
            if as_hot_as_year_one:
                self.state.T_inlet.mark_stale()
                self.state.T_inlet.update(self.history.T_inlet[0])
            raise NegativeNetPowerError("surface plant net_power_W=-1.0 W is negative (forced by test)")
        original(self)

    monkeypatch.setattr(GraphSurface, "check_operable", negative_from_year)


def _pump_outgrows_the_plant_from_year(monkeypatch: pytest.MonkeyPatch, year: int) -> None:
    """Make the downhole pump's draw, as checked each interval, larger than any plant's output from interval ``year`` on."""
    original = WellComponent._downhole_pump_item

    def pump_outgrows_the_plant(self: WellComponent, basis: SizingBasis) -> CostItem:
        item = original(self, basis)
        if basis is SizingBasis.LAST_STEP and len(self.time_history.dt) >= year:
            return dataclasses.replace(item, parasitic_power_W=1.0e12)
        return item

    monkeypatch.setattr(WellComponent, "_downhole_pump_item", pump_outgrows_the_plant)


def _failing_in_interval(monkeypatch: pytest.MonkeyPatch, failing: int, error: Exception) -> Workflow:
    """A workflow whose sync interval ``failing`` raises ``error`` once it has solved."""
    wf = _workflow()
    orchestrator = type(wf._orchestrator)
    original = orchestrator.run_interval

    def run_interval(self: SystemDirect, i: int) -> None:
        original(self, i)
        if i == failing:
            raise error

    monkeypatch.setattr(orchestrator, "run_interval", run_interval)
    return wf


def test_a_cooled_plant_with_negative_output_is_shut_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Negative output in year 3, with the produced fluid cooler than in year 1, ends the run there."""
    _negative_output_in_year(monkeypatch, _COOLED_YEAR)
    wf = _workflow()
    wf.run()

    assert wf.shut_in is not None
    assert wf.shut_in.time == pytest.approx(_COOLED_YEAR * YEAR_TO_SECOND)
    assert wf.shut_in.reason.startswith("NegativeNetPowerError")
    assert wf.shut_in.T_produced < wf.shut_in.T_produced_initial
    for component in wf._orchestrator.components.values():
        assert len(component.time_history.dt) == _COOLED_YEAR


def test_a_shut_in_plant_keeps_its_last_accepted_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every component is left as it was at the end of the last year it operated, not mid-way through the failed one."""
    _negative_output_in_year(monkeypatch, _COOLED_YEAR)
    wf = _workflow()
    wf.run()

    reservoir = wf._orchestrator.components["reservoir"]
    assert reservoir.state.T_outlet.get_fresh() == reservoir.history.T_outlet[-1]
    assert reservoir.outlet.h.get_fresh() == reservoir.history.h_outlet[-1]


def test_the_lcoe_of_a_shut_in_plant_is_an_annuity_over_the_years_it_operated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Net power is averaged over the two years the plant ran, and CAPEX is repaid, with O&M, over those two years."""
    full = _workflow()
    full.run()
    _negative_output_in_year(monkeypatch, _COOLED_YEAR)
    shut = _workflow()
    shut.run()

    economic = shut._economic
    assert isinstance(economic, DoubletEconomicComponent)
    econ = economic.state
    assert econ.operating_fraction.get_fresh() == pytest.approx(_COOLED_YEAR / _YEARS)
    assert econ.shut_in_time.get_fresh() == pytest.approx(_COOLED_YEAR * YEAR_TO_SECOND)
    surface = shut._orchestrator.components["surface"]
    # Parasitic loads take the rest; nothing is averaged in for the years after the shut-in.
    assert 0 < econ.net_power_W.get_fresh() < sum(surface.history.net_power_W) / _COOLED_YEAR
    assert econ.net_power_W.get_fresh() > 0.5 * sum(surface.history.net_power_W) / _COOLED_YEAR

    d = economic.discount_rate
    crf = d * (1 + d) ** _COOLED_YEAR / ((1 + d) ** _COOLED_YEAR - 1)
    capex = econ.CAPEX_total.get_fresh()
    kwh_per_year = econ.net_power_W.get_fresh() * W_TO_KW * economic.capacity_factor * YEAR_TO_HOUR
    assert econ.LCOE.get_fresh() == pytest.approx(
        (capex * crf + econ.OPEX.get_fresh()) / kwh_per_year,
        rel=1e-12,
    )

    full_econ = full._economic.state  # type: ignore[union-attr]
    assert full.shut_in is None
    assert full_econ.shut_in_time.get_fresh() == float("inf")
    assert full_econ.operating_fraction.get_fresh() == 1.0
    assert full_econ.LCOE.get_fresh() < econ.LCOE.get_fresh()


@pytest.mark.parametrize("save_interval", [3, None])
def test_a_shut_in_does_not_depend_on_what_is_recorded(
    monkeypatch: pytest.MonkeyPatch,
    save_interval: int | None,
) -> None:
    """Recording fewer steps, or none, shuts the plant in at the same time: the cooling is not read from the record."""
    text = (_TEMPLATES / "hydro_sf_electric.yml").read_text(encoding="utf-8")
    config: dict[str, Any] = yaml.safe_load(text)
    config["sim_config"]["num_tsteps"] = _YEARS
    config["sim_config"]["dt_years"] = 1.0
    for block in config["components"].values():
        block["save_interval"] = save_interval
    wf = Workflow(config)

    orchestrator = type(wf._orchestrator)
    original_run_interval = orchestrator.run_interval
    original_check = GraphSurface.check_operable
    solving: list[int] = []

    def run_interval(self: SystemDirect, i: int) -> None:
        solving.append(i)
        original_run_interval(self, i)

    def negative_from_year(self: GraphSurface) -> None:
        if solving and solving[-1] >= _COOLED_YEAR:
            raise NegativeNetPowerError("surface plant net_power_W=-1.0 W is negative (forced by test)")
        original_check(self)

    monkeypatch.setattr(orchestrator, "run_interval", run_interval)
    monkeypatch.setattr(GraphSurface, "check_operable", negative_from_year)
    wf.run()

    assert wf.shut_in is not None
    assert wf.shut_in.time == pytest.approx(_COOLED_YEAR * YEAR_TO_SECOND)


def test_negative_output_without_cooling_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    """If the produced fluid is as hot as in year 1, cooling did not stop the plant, so the failure is raised."""
    _negative_output_in_year(monkeypatch, _COOLED_YEAR, as_hot_as_year_one=True)
    with pytest.raises(NegativeNetPowerError, match="forced by test"):
        _workflow().run()


def test_negative_output_in_the_first_year_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    """In the first year negative output means the design does not work at all, so it is raised."""
    _negative_output_in_year(monkeypatch, 0)
    with pytest.raises(NegativeNetPowerError, match="forced by test"):
        _workflow().run()


def test_a_well_turning_two_phase_once_the_fluid_has_cooled_shuts_the_plant_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``SaturationError`` solving a year after the produced fluid has cooled ends the run there, keeping the years before."""
    failing = _COOLED_YEAR + 1
    wf = _failing_in_interval(
        monkeypatch,
        failing,
        SaturationError("fluid two-phase in the well (forced by test)"),
    )
    wf.run()

    assert wf.shut_in is not None
    assert wf.shut_in.time == pytest.approx(failing * YEAR_TO_SECOND)
    assert wf.shut_in.reason.startswith("SaturationError")
    assert wf.shut_in.T_produced < wf.shut_in.T_produced_initial
    for component in wf._orchestrator.components.values():
        assert len(component.time_history.dt) == failing


@pytest.mark.parametrize("failing", [0, 1], ids=["first_year", "not_yet_cooled"])
def test_a_well_turning_two_phase_before_the_fluid_has_cooled_is_raised(
    monkeypatch: pytest.MonkeyPatch,
    failing: int,
) -> None:
    """In the first year, or before the produced fluid has cooled, a ``SaturationError`` is a failed design, not a shut-in."""
    wf = _failing_in_interval(
        monkeypatch,
        failing,
        SaturationError("fluid two-phase in the well (forced by test)"),
    )
    with pytest.raises(SaturationError, match="forced by test"):
        wf.run()


@pytest.mark.parametrize(
    "error",
    [
        InvalidPowerStateError("condensate_pump reports P=-1.0 W (negative) (forced by test)"),
        FrackingViolationError("forced by test"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_a_failure_after_the_first_year_is_raised(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Any other failed solve is raised in any year, even once the produced fluid has cooled: it is never a shut-in."""
    wf = _failing_in_interval(monkeypatch, _COOLED_YEAR, error)
    with pytest.raises(type(error), match="forced by test"):
        wf.run()


def test_the_check_counts_the_same_net_power_as_the_economics() -> None:
    """In a one-year run with a pumped well, the net power checked after parasitic loads is the economics' ``net_power_W``."""
    text = (_TEMPLATES / "hydro_sf_electric.yml").read_text(encoding="utf-8")
    config: dict[str, Any] = yaml.safe_load(text)
    config["sim_config"]["num_tsteps"] = 1
    config["sim_config"]["dt_years"] = 1.0
    # High enough that the production well's downhole pump has to run.
    config["sim_config"]["target_extraction_pressure"] = 3_000_000
    wf = Workflow(config)
    wf.run()

    economic = wf._economic
    assert isinstance(economic, DoubletEconomicComponent)
    net_w, surface_w, loads = economic._net_power_now(wf._orchestrator.components)
    assert any(name.endswith(":downhole_pump") and w > 0 for name, w in loads.items())
    assert any(":cooling_fans:" in name and w > 0 for name, w in loads.items())
    assert net_w == pytest.approx(surface_w - sum(loads.values()))
    assert net_w == pytest.approx(economic.state.net_power_W.get_fresh(), rel=1e-12)


def test_negative_net_power_after_parasitic_loads_shuts_the_plant_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """A surface plant with positive net power whose downhole pump takes more than that is shut in, once cooled."""
    _pump_outgrows_the_plant_from_year(monkeypatch, _COOLED_YEAR)
    wf = _workflow()
    wf.run()

    assert wf.shut_in is not None
    assert wf.shut_in.time == pytest.approx(_COOLED_YEAR * YEAR_TO_SECOND)
    assert wf.shut_in.reason.startswith("NegativeNetPowerError: plant net_power_W=")
    assert "after parasitic loads" in wf.shut_in.reason
    surface = wf._orchestrator.components["surface"]
    assert all(p > 0 for p in surface.history.net_power_W)


def test_negative_net_power_after_parasitic_loads_in_the_first_year_is_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In the first year the same shortfall means the design never delivered power, so it is raised."""
    _pump_outgrows_the_plant_from_year(monkeypatch, 0)
    with pytest.raises(NegativeNetPowerError, match="after parasitic loads"):
        _workflow().run()
