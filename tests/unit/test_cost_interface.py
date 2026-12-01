# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The interface through which components report their costs and output to the economic component."""

from __future__ import annotations

import dataclasses

import pytest

from tango_core.components.registry import COMPONENT_REGISTRY
from tango_core.components.reservoir.lumped import LumpedReservoir
from tango_core.components.surface.base import SurfaceComponent
from tango_core.components.well.base import WellRole
from tango_core.components.well.lumped import (
    LumpedInjectionWell,
    LumpedProductionWell,
    LumpedProductionWellWithPump,
)
from tango_core.core.component import FlowComponent
from tango_core.core.costs import CostCategory, CostContext, CostItem, OmBasis, SizingBasis
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import TimeStep


class _SurfaceWithoutNetOutput(SurfaceComponent):
    """A surface that solves but does not say what it delivers."""

    def init(self) -> None:
        """Nothing to set up."""

    def solve(self, inlet: Stream, step: TimeStep) -> Stream:  # noqa: ARG002
        """Pass the stream through."""
        return inlet


def test_surface_without_net_output_cannot_be_built() -> None:
    """A surface class that does not implement ``net_output`` fails when built, not at the end of the run."""
    with pytest.raises(TypeError, match="net_output"):
        _SurfaceWithoutNetOutput.model_construct()


class _FlowWithoutCostItems(FlowComponent):
    """A flow component that does not say what it costs."""

    def init(self) -> None:
        """Nothing to set up."""

    def solve(self, inlet: Stream, step: TimeStep) -> Stream:  # noqa: ARG002
        """Pass the stream through."""
        return inlet


def test_flow_component_without_cost_items_raises_naming_the_class() -> None:
    """The base raises instead of costing an unimplemented component at 0."""
    component = _FlowWithoutCostItems.model_construct()
    with pytest.raises(NotImplementedError, match="_FlowWithoutCostItems"):
        component.cost_items(SizingBasis.AVERAGE, CostContext())


_FLOW_TYPES = sorted(
    {cls for cls in COMPONENT_REGISTRY.values() if issubclass(cls, FlowComponent)},
    key=lambda cls: cls.__name__,
)
# Flow types whose costs have not moved into them yet (task 3.3); each one leaves this set with its move.
_NOT_YET_COSTED = {"GraphSurface"}
_NOT_YET = pytest.mark.xfail(strict=True, reason="Its cost formulas have not moved into it yet.")


@pytest.mark.parametrize(
    "cls",
    [
        pytest.param(cls, marks=_NOT_YET if cls.__name__ in _NOT_YET_COSTED else (), id=cls.__name__)
        for cls in _FLOW_TYPES
    ],
)
def test_every_registered_flow_type_implements_cost_items(cls: type[FlowComponent]) -> None:
    """Every flow type in the registry, grouped and external-model ones included, implements ``cost_items``."""
    assert cls.cost_items is not FlowComponent.cost_items, f"{cls.__name__} does not implement cost_items()"


@pytest.mark.parametrize("cls", _FLOW_TYPES, ids=lambda cls: cls.__name__)
def test_every_registered_flow_type_implements_drilling_quantities(cls: type[FlowComponent]) -> None:
    """Every flow type in the registry says what it drills, even if that is nothing."""
    assert cls.drilling_quantities is not FlowComponent.drilling_quantities, (
        f"{cls.__name__} does not implement drilling_quantities()"
    )


def test_flow_component_without_drilling_quantities_raises_naming_the_class() -> None:
    """The base raises instead of drilling an unimplemented component for free."""
    with pytest.raises(NotImplementedError, match="_FlowWithoutCostItems"):
        _FlowWithoutCostItems.model_construct().drilling_quantities()


def test_split_production_well_is_one_asset_group() -> None:
    """The lower and upper sections of a production well share the production group; injection has its own."""
    injection = LumpedInjectionWell.model_construct(component_idx=0, well_length=3000.0, diameter=0.2)
    lower = LumpedProductionWell.model_construct(component_idx=2, well_length=2000.0, diameter=0.2)
    upper = LumpedProductionWellWithPump.model_construct(component_idx=3, well_length=1000.0, diameter=0.2)
    sections = [q for well in (injection, lower, upper) for q in well.drilling_quantities()]
    assert [(q.role, q.length_m, q.asset_group) for q in sections] == [
        (WellRole.INJECTION, 3000.0, "injection:0"),
        (WellRole.PRODUCTION, 2000.0, "production"),
        (WellRole.PRODUCTION, 1000.0, "production"),
    ]


def test_well_without_a_pump_has_no_cost_items() -> None:
    """A well's drilling is reported as quantities, so a well without equipment reports no items."""
    well = LumpedProductionWell.model_construct(component_idx=2, well_length=2000.0, diameter=0.2)
    assert well.cost_items(SizingBasis.AVERAGE, CostContext()) == []


def test_reservoir_has_no_costs() -> None:
    """The reservoir reports no equipment; the wells that reach it are costed as wells."""
    reservoir = LumpedReservoir.model_construct()
    assert reservoir.cost_items(SizingBasis.AVERAGE, CostContext()) == []
    assert reservoir.drilling_quantities() == []


def test_cost_item_defaults_to_the_capex_fraction() -> None:
    """An item with no O&M basis given takes the project's fraction of its CAPEX, with no fixed O&M."""
    item = CostItem(name="turbine:T1", category=CostCategory.SURFACE_PLANT, capex_usd=1.0e6)
    assert item.om_basis is OmBasis.CAPEX_FRACTION
    assert item.fixed_om_usd_per_year == 0.0
    assert item.parasitic_power_W == 0.0


def test_cost_item_with_both_om_bases_is_rejected() -> None:
    """A fixed O&M on a ``CAPEX_FRACTION`` item would be ignored or double counted, so it is an error."""
    with pytest.raises(ValueError, match="CAPEX_FRACTION"):
        CostItem(
            name="plant",
            category=CostCategory.SURFACE_PLANT,
            capex_usd=1.0e6,
            fixed_om_usd_per_year=5.0e4,
        )


@pytest.mark.parametrize("fixed_om", [0.0, 5.0e4])
def test_fixed_item_takes_its_own_om(fixed_om: float) -> None:
    """A ``FIXED`` item carries its own O&M; 0 means none."""
    item = CostItem(
        name="plant",
        category=CostCategory.SURFACE_PLANT,
        capex_usd=1.0e6,
        om_basis=OmBasis.FIXED,
        fixed_om_usd_per_year=fixed_om,
    )
    assert item.fixed_om_usd_per_year == fixed_om


@pytest.mark.parametrize("field_name", ["capex_usd", "fixed_om_usd_per_year", "parasitic_power_W"])
@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_cost_item_rejects_non_finite_numbers(field_name: str, value: float) -> None:
    """A NaN or infinite figure is an error at the item, not a NaN LCOE at the end."""
    kwargs: dict[str, object] = {"capex_usd": 1.0, "om_basis": OmBasis.FIXED, field_name: value}
    with pytest.raises(ValueError, match=field_name):
        CostItem(name="item", category=CostCategory.SURFACE_PLANT, **kwargs)  # type: ignore[arg-type]


def test_cost_item_needs_a_name() -> None:
    """An unnamed item could not be told apart in the economic component's report."""
    with pytest.raises(ValueError, match="name"):
        CostItem(name="", category=CostCategory.SURFACE_PLANT, capex_usd=1.0)


def test_cost_item_is_frozen() -> None:
    """A reported item cannot be changed after the component returns it."""
    item = CostItem(name="item", category=CostCategory.SURFACE_PLANT, capex_usd=1.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        item.capex_usd = 2.0  # type: ignore[misc]
