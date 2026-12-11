# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Tests for sizing equipment on its peak load (``SizingBasis.PEAK``, ``DoubletEconomicComponent.sizing_basis``).

Capital cost follows the sizing basis; the electricity pumps and fans draw
and the plant's output are energy, so they stay averaged whatever the basis.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tango_core.components.economic.doublet import DoubletEconomicComponent
from tango_core.components.surface.graph import GraphSurface
from tango_core.components.surface.plant_costs import installed_cost, turbine_generator_cost
from tango_core.core.costs import CostContext, RunningMean, SizingBasis
from tango_core.workflows.workflow import Workflow

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
# EGS_electric's produced brine cools over these steps, so its turbine's power falls and its peak is the first step's.
_STEPS = 6


def _egs(sizing_basis: str | None = None) -> Workflow:
    cfg: dict[str, Any] = yaml.safe_load((_TEMPLATES / "EGS_electric.yml").read_text(encoding="utf-8"))
    cfg["sim_config"]["num_tsteps"] = _STEPS
    if sizing_basis is not None:
        cfg["economic"]["sizing_basis"] = sizing_basis
    wf = Workflow(cfg)
    wf.run()
    return wf


def _economic(wf: Workflow) -> DoubletEconomicComponent:
    economic = wf._economic
    assert isinstance(economic, DoubletEconomicComponent)
    return economic


def test_the_peak_is_the_value_of_largest_magnitude_with_its_sign() -> None:
    """A pump's power is negative: its peak is its most negative value, not its largest."""
    running = RunningMean()
    for value in (1.0, -3.0, 2.0, 3.0):
        running.add(value, 1.0)
    assert running.peak == -3.0
    assert running.mean() == pytest.approx(0.75)


def test_equipment_is_sized_on_its_peak_by_default() -> None:
    """With no ``sizing_basis`` given, the turbine is priced on its largest power over the run."""
    wf = _egs()
    assert _economic(wf).sizing_basis is SizingBasis.PEAK
    surface = wf._orchestrator.components["surface"]
    assert isinstance(surface, GraphSurface)

    # TESPy reports a turbine's output as negative power; the peak is the largest output.
    powers = surface.history.node_history["turbine"]["P"]
    peak_w = max(powers, key=abs)
    assert abs(peak_w) > abs(sum(powers) / len(powers))
    [turbine] = [
        item for item in surface.cost_items(SizingBasis.PEAK, CostContext()) if item.name == "turbine:turbine"
    ]
    assert turbine.capex_usd == pytest.approx(installed_cost(turbine_generator_cost(peak_w)), rel=1e-12)


def test_peak_sizing_raises_capital_cost_and_leaves_energy_averaged() -> None:
    """Against the average, peak sizing costs more plant, and the same net power, parasitic load and pipe."""
    peak = _economic(_egs("peak")).state
    average = _economic(_egs("average")).state

    assert peak.CAPEX_surface_plant.get_fresh() > average.CAPEX_surface_plant.get_fresh()
    assert peak.LCOE.get_fresh() > average.LCOE.get_fresh()
    for name in ("net_power_W", "net_thermal_W", "CAPEX_surface_pipes", "CAPEX_well"):
        assert getattr(peak, name).get_fresh() == getattr(average, name).get_fresh(), name
