# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The interface through which components report their costs and output to the economic component."""

from __future__ import annotations

import dataclasses

import pytest

from tango_core.components.economic.doublet import DoubletEconomicComponent, EconomicState
from tango_core.components.registry import COMPONENT_REGISTRY
from tango_core.components.reservoir.lumped import LumpedReservoir
from tango_core.components.surface.base import NetOutput, SurfaceComponent
from tango_core.components.well.base import WellRole
from tango_core.components.well.lumped import (
    LumpedInjectionWell,
    LumpedProductionWell,
    LumpedProductionWellWithPump,
)
from tango_core.core.component import FlowComponent
from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.costs import CostCategory, CostContext, CostItem, DrillingQuantity, OmBasis, SizingBasis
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


@pytest.mark.parametrize("cls", _FLOW_TYPES, ids=lambda cls: cls.__name__)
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


# ---------------------------------------------------------------------------
# The economic component combines what the components report
# ---------------------------------------------------------------------------

_MODULE_CAPEX_USD = 4.0e6
_MODULE_OM_USD_PER_YEAR = 1.0e5
_MODULE_NET_POWER_W = 2.0e6
_MODULE_PARASITIC_W = 1.0e5
_LIFETIME_S = 30.0 * YEAR_TO_SECOND


class _ModulePlant(SurfaceComponent):
    """A surface that is not a TESPy network: one module with a capital cost, a fixed O&M and a parasitic load."""

    om_basis: OmBasis = OmBasis.FIXED

    def init(self) -> None:
        """Nothing to set up."""

    def solve(self, inlet: Stream, step: TimeStep) -> Stream:  # noqa: ARG002
        """Pass the stream through."""
        return inlet

    def net_output(self, basis: SizingBasis) -> NetOutput:  # noqa: ARG002
        """A fixed net output."""
        return NetOutput(electric_W=_MODULE_NET_POWER_W, thermal_W=0.0)

    def drilling_quantities(self) -> list[DrillingQuantity]:
        """Nothing drilled."""
        return []

    def cost_items(self, basis: SizingBasis, context: CostContext) -> list[CostItem]:  # noqa: ARG002
        """One module, with its own O&M unless ``om_basis`` says otherwise."""
        fixed = self.om_basis is OmBasis.FIXED
        return [
            CostItem(
                name="module",
                category=CostCategory.SURFACE_PLANT,
                capex_usd=_MODULE_CAPEX_USD,
                om_basis=self.om_basis,
                fixed_om_usd_per_year=_MODULE_OM_USD_PER_YEAR if fixed else 0.0,
                parasitic_power_W=_MODULE_PARASITIC_W,
            ),
        ]


def _solved(om_basis: OmBasis) -> EconomicState:
    economic = DoubletEconomicComponent.from_dict(
        {"component_idx": -1, "project_maturity": "green_field", "discount_rate": 0.095},
    )
    assert isinstance(economic, DoubletEconomicComponent)
    economic.solve({"surface": _ModulePlant.model_construct(om_basis=om_basis)}, _LIFETIME_S)
    return economic.state


def test_a_surface_that_is_not_a_tespy_network_is_costed() -> None:
    """Its plant item counts in the plant and total CAPEX, and its parasitic load comes off its net output."""
    s = _solved(OmBasis.FIXED)
    assert s.CAPEX_surface_plant.get_fresh() == _MODULE_CAPEX_USD
    assert s.CAPEX_surface_pipes.get_fresh() == 0.0
    assert s.CAPEX_total.get_fresh() == pytest.approx(
        s.CAPEX_well.get_fresh()
        + s.CAPEX_permitting.get_fresh()
        + s.CAPEX_exploration.get_fresh()
        + _MODULE_CAPEX_USD,
        rel=1e-12,
    )
    assert s.net_power_W.get_fresh() == _MODULE_NET_POWER_W - _MODULE_PARASITIC_W


def test_an_item_with_its_own_om_replaces_the_fraction() -> None:
    """A ``FIXED`` item adds its own O&M and is left out of the fraction; the rest of the CAPEX keeps it (D10)."""
    fixed = _solved(OmBasis.FIXED)
    fraction = _solved(OmBasis.CAPEX_FRACTION)
    opex_cost_fraction = 0.045
    capex_total = fixed.CAPEX_total.get_fresh()
    assert fraction.CAPEX_total.get_fresh() == capex_total
    assert fraction.OPEX.get_fresh() == pytest.approx(opex_cost_fraction * capex_total, rel=1e-12)
    assert fixed.OPEX.get_fresh() == pytest.approx(
        opex_cost_fraction * (capex_total - _MODULE_CAPEX_USD) + _MODULE_OM_USD_PER_YEAR,
        rel=1e-12,
    )
    assert fixed.LCOE.get_fresh() < fraction.LCOE.get_fresh()
