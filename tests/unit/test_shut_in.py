# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Tests for the shut-in of a plant that can no longer operate (``SystemDirect.run``).

A failure from ``SHUT_IN_ERRORS`` after the first interval stops the run
there: the record keeps every interval before it, the components are left
in their last accepted state, and the economics count zero output for the
rest of the lifetime. The same failure in the first interval, and any other
failure at any time, is raised.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tango_core.components.surface.graph import GraphSurface
from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.errors import FrackingViolationError, NegativeNetPowerError, SaturationError
from tango_core.orchestrators.system_direct import SystemDirect
from tango_core.workflows.workflow import Workflow

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
_YEARS = 4


def _workflow() -> Workflow:
    text = (_TEMPLATES / "hydro_sf_electric.yml").read_text(encoding="utf-8")
    config: dict[str, Any] = yaml.safe_load(text)
    config["sim_config"]["num_tsteps"] = _YEARS
    config["sim_config"]["dt_years"] = 1.0
    return Workflow(config)


def _failing_in_interval(monkeypatch: pytest.MonkeyPatch, failing: int, error: Exception) -> Workflow:
    """A workflow whose sync interval ``failing`` raises ``error`` once it has solved."""
    wf = _workflow()
    orchestrator = type(wf._orchestrator)  # noqa: SLF001
    original = orchestrator.run_interval

    def run_interval(self: SystemDirect, i: int) -> None:
        original(self, i)
        if i == failing:
            raise error

    monkeypatch.setattr(orchestrator, "run_interval", run_interval)
    return wf


def test_a_plant_that_stops_operating_is_shut_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure in year 3 ends the run there: two years recorded, and why it stopped."""
    error = SaturationError("produced fluid flashes in the well (forced by test)")
    wf = _failing_in_interval(monkeypatch, 2, error)
    wf.run()

    assert wf.shut_in is not None
    assert wf.shut_in.time == pytest.approx(2 * YEAR_TO_SECOND)
    assert wf.shut_in.reason.startswith("SaturationError: produced fluid flashes")
    for component in wf._orchestrator.components.values():  # noqa: SLF001
        assert len(component.time_history.dt) == 2


def test_a_shut_in_plant_keeps_its_last_accepted_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every component is left as it was at the end of the last year it operated, not mid-way through the failed one."""
    wf = _failing_in_interval(monkeypatch, 2, SaturationError("forced by test"))
    wf.run()

    reservoir = wf._orchestrator.components["reservoir"]  # noqa: SLF001
    assert reservoir.state.T_outlet.get_fresh() == reservoir.history.T_outlet[-1]
    assert reservoir.outlet.h.get_fresh() == reservoir.history.h_outlet[-1]


def test_the_economics_count_no_output_after_the_shut_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Net power is averaged over the whole lifetime with zero after the shut-in, and LCOE is costed on that."""
    full = _workflow()
    full.run()
    shut = _failing_in_interval(monkeypatch, 2, SaturationError("forced by test"))
    shut.run()

    econ = shut._economic.state  # type: ignore[union-attr]  # noqa: SLF001
    assert econ.operating_fraction.get_fresh() == pytest.approx(2 / _YEARS)
    assert econ.shut_in_time.get_fresh() == pytest.approx(2 * YEAR_TO_SECOND)
    surface = shut._orchestrator.components["surface"]  # noqa: SLF001
    operating_mean = sum(surface.history.net_power_W) / 2
    # Parasitic loads the economics subtract keep this from being exact; the scaling is.
    assert econ.net_power_W.get_fresh() < operating_mean * 2 / _YEARS
    full_econ = full._economic.state  # type: ignore[union-attr]  # noqa: SLF001
    assert full.shut_in is None
    assert full_econ.shut_in_time.get_fresh() == float("inf")
    assert full_econ.operating_fraction.get_fresh() == 1.0
    assert full_econ.LCOE.get_fresh() < econ.LCOE.get_fresh()


def test_negative_output_after_the_first_year_shuts_the_plant_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """The surface plant's operability check, not only a failed solve, shuts the plant in."""

    def negative_from_year_two(self: GraphSurface) -> None:
        if len(self.history.net_power_W) >= 1:
            raise NegativeNetPowerError("surface plant net_power_W=-1.0 W is negative (forced by test)")

    monkeypatch.setattr(GraphSurface, "check_operable", negative_from_year_two)
    wf = _workflow()
    wf.run()

    assert wf.shut_in is not None
    assert wf.shut_in.time == pytest.approx(YEAR_TO_SECOND)
    assert "NegativeNetPowerError" in wf.shut_in.reason


def test_a_plant_that_never_operated_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """In the first year the same failure means the design does not work at all, so it is raised."""
    wf = _failing_in_interval(monkeypatch, 0, SaturationError("forced by test"))
    with pytest.raises(SaturationError, match="forced by test"):
        wf.run()


def test_a_design_limit_is_raised_whenever_it_is_met(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fracking violation is a design limit, not the reservoir running out of heat: it is never a shut-in."""
    wf = _failing_in_interval(monkeypatch, 2, FrackingViolationError("forced by test"))
    with pytest.raises(FrackingViolationError, match="forced by test"):
        wf.run()
