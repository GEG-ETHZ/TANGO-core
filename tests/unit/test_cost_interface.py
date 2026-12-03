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
from tango_core.components.well.grouped_subsurface import profile_friction_loss_Pa
from tango_core.components.well.lumped import (
    LumpedInjectionWell,
    LumpedProductionWell,
    LumpedProductionWellWithPump,
)
from tango_core.core.component import FlowComponent
from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.costs import (
    FRICTION_LOSS_QUANTITY,
    CostCategory,
    CostContext,
    CostItem,
    DrillingQuantity,
    OmBasis,
    RunningMean,
    SizingAccumulators,
    SizingBasis,
    StartupPumpSizing,
)
from tango_core.core.fluid_state import FluidState
from tango_core.core.fluid_utils import mean_velocity, pressure_drop_friction, reynolds_number
from tango_core.core.physics_models import FrictionModel, compute_friction_factor
from tango_core.core.specs import Common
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


@pytest.mark.parametrize("cls", _FLOW_TYPES, ids=lambda cls: cls.__name__)
def test_every_registered_flow_type_implements_startup_friction_loss(cls: type[FlowComponent]) -> None:
    """Every flow type in the registry says what its flow loses to friction, even if that is nothing."""
    assert cls.startup_friction_loss_Pa is not FlowComponent.startup_friction_loss_Pa, (
        f"{cls.__name__} does not implement startup_friction_loss_Pa()"
    )


def test_flow_component_without_startup_friction_loss_raises_naming_the_class() -> None:
    """The base raises instead of leaving an unimplemented component's friction out of the startup pump."""
    with pytest.raises(NotImplementedError, match="_FlowWithoutCostItems"):
        _FlowWithoutCostItems.model_construct().startup_friction_loss_Pa()


def test_running_mean_keeps_the_first_value() -> None:
    """The first value added stays the first, whatever comes after; a quantity never reported gives 0."""
    running = RunningMean()
    for value, dt in ((3.0, 1.0), (5.0, 2.0), (7.0, 1.0)):
        running.add(value, dt)
    assert running.first == 3.0
    sizing = SizingAccumulators()
    sizing.add({"a": 2.0}, 1.0)
    sizing.add({"a": 4.0, "b": 6.0}, 1.0)
    assert (sizing.first("a"), sizing.first("b"), sizing.first("never")) == (2.0, 6.0, 0.0)


# ---------------------------------------------------------------------------
# The friction a pump must beat to start a thermosiphon's flow
# ---------------------------------------------------------------------------


def _first_step_friction(friction_pa: float) -> SizingAccumulators:
    """Accumulators whose first step lost ``friction_pa`` to friction, and a later step twice that."""
    sizing = SizingAccumulators()
    sizing.add({FRICTION_LOSS_QUANTITY: friction_pa}, 1.0)
    sizing.add({FRICTION_LOSS_QUANTITY: 2.0 * friction_pa}, 1.0)
    return sizing


def _loop_friction(components: dict[str, FlowComponent], sizing: StartupPumpSizing) -> float:
    economic = DoubletEconomicComponent.from_dict(
        {
            "component_idx": -1,
            "project_maturity": "green_field",
            "discount_rate": 0.095,
            "startup_pump_sizing": sizing,
        },
    )
    assert isinstance(economic, DoubletEconomicComponent)
    return economic._loop_friction_loss(components)  # noqa: SLF001


def _thermosiphon(production_pump_target_pa: float) -> dict[str, FlowComponent]:
    """Injection well, reservoir, and production well with first-step friction 100, 200, and 300 Pa."""
    return {
        "injection_well": LumpedInjectionWell.model_construct(sizing=_first_step_friction(100.0)),
        "reservoir": LumpedReservoir.model_construct(sizing=_first_step_friction(200.0)),
        "production_well": LumpedProductionWellWithPump.model_construct(
            sizing=_first_step_friction(300.0),
            target_extraction_pressure=production_pump_target_pa,
        ),
    }


def test_loop_friction_is_every_component_s_first_step_friction() -> None:
    """Without a pump to start the flow, the startup pump beats each component's first-step friction, summed."""
    assert _loop_friction(_thermosiphon(0.0), StartupPumpSizing.FIRST_STEP_FRICTION) == 600.0


def test_production_well_pump_starts_the_flow() -> None:
    """A production-well pump starts the flow itself, so there is no friction for a startup pump to beat."""
    assert _loop_friction(_thermosiphon(5.0e6), StartupPumpSizing.FIRST_STEP_FRICTION) == 0.0


def test_no_startup_pump_sizing() -> None:
    """``StartupPumpSizing.NONE`` sizes no startup pump."""
    assert _loop_friction(_thermosiphon(0.0), StartupPumpSizing.NONE) == 0.0


def _water() -> Common:
    return Common(
        fluid_name="H2O",
        rock_density=2650.0,
        rock_cp=1000.0,
        rock_k=2.1,
        thermal_gradient=0.035,
        surface_temperature=284.15,
        surface_pressure=1.0e5,
    )


def test_profile_friction_is_darcy_weisbach_per_element() -> None:
    """A reported profile's friction is each element's Darcy-Weisbach loss, at its nodes' mean density and viscosity."""
    common = _water()
    diameter, roughness, mass_rate = 0.15, 5.5e-5, 7.8
    s_nodes = [0.0, 1000.0, 3000.0]
    P_nodes = [1.0e7, 2.0e7, 3.0e7]
    h_nodes = [2.0e5, 2.1e5, 2.2e5]
    expected = 0.0
    for i in range(2):
        first = FluidState.with_HP("H2O", h_nodes[i], P_nodes[i], common.coolprop_backend)
        second = FluidState.with_HP("H2O", h_nodes[i + 1], P_nodes[i + 1], common.coolprop_backend)
        rho, mu = (first.rho + second.rho) / 2, (first.mu + second.mu) / 2
        factor = compute_friction_factor(
            FrictionModel.HAALAND,
            reynolds_number(mass_rate, diameter, mu),
            diameter,
            roughness,
        )
        expected += pressure_drop_friction(
            factor,
            s_nodes[i + 1] - s_nodes[i],
            diameter,
            rho,
            mean_velocity(mass_rate, rho, diameter),
        )
    computed = profile_friction_loss_Pa(
        s_nodes,
        P_nodes,
        h_nodes,
        [mass_rate, mass_rate],
        diameter=diameter,
        roughness=roughness,
        friction_model=FrictionModel.HAALAND,
        common=common,
    )
    assert computed == pytest.approx(expected, rel=1e-12)
    assert computed > 0.0


def test_profile_with_mismatched_lengths_is_rejected() -> None:
    """An element count that doesn't match the nodes is an error, not a friction from misaligned arrays."""
    with pytest.raises(ValueError, match="one mass rate per element"):
        profile_friction_loss_Pa(
            [0.0, 1000.0],
            [1.0e7, 2.0e7],
            [2.0e5, 2.1e5],
            [7.8, 7.8],
            diameter=0.15,
            roughness=5.5e-5,
            friction_model=FrictionModel.HAALAND,
            common=_water(),
        )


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

    def startup_friction_loss_Pa(self) -> float:
        """No friction."""
        return 0.0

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
