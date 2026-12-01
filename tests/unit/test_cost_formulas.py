# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Pin every cost formula of the economic model to fixed inputs and outputs.

Each test calls one formula with fixed inputs and compares its output with
a value recorded from the code before any formula moved out of
``DoubletEconomicComponent``. When a formula moves into the component that
owns the equipment, its test follows it and the pinned value stays the
same; a different value means the move changed the formula.
"""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from tango_core.components.economic.doublet import DoubletEconomicComponent
from tango_core.components.surface.graph import GraphSurface
from tango_core.components.well.base import WellRole
from tango_core.components.well.lumped import LumpedProductionWellWithPump, ProductionWellWithPumpHistory
from tango_core.core.costs import CostCategory, CostContext, DrillingQuantity, SizingBasis
from tango_core.core.economic_constants import PPI_O_AND_G, X_IC_WELLS, X_PC_WELLS
from tango_core.core.time_stepping import TimeHistory

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
_REL = 1e-12
_DURATIONS = (1.0, 3.0)
_LIFETIME_YEARS = 30.0
_CAPEX_TOTAL_USD = 5.0e7
_NET_POWER_W = 1.5e6
_NET_THERMAL_W = 4.0e5


def _economic(**overrides: Any) -> DoubletEconomicComponent:
    """A green-field economic component with default coefficients."""
    cfg = {"component_idx": -1, "project_maturity": "green_field", "discount_rate": 0.095, **overrides}
    economic = DoubletEconomicComponent.from_dict(cfg)
    assert isinstance(economic, DoubletEconomicComponent)
    return economic


def _drilling() -> list[DrillingQuantity]:
    """Injection, horizontal, and a production well split into a lower and an upper section, in the default groups."""
    return [
        DrillingQuantity(WellRole.INJECTION, 3000.0, 0.2, "injection:0"),
        DrillingQuantity(WellRole.HORIZONTAL, 2000.0, 0.2, "horizontal:1"),
        DrillingQuantity(WellRole.PRODUCTION, 2000.0, 0.2, "production"),
        DrillingQuantity(WellRole.PRODUCTION, 1000.0, 0.2, "production"),
    ]


_PUMP_PARASITIC_W = 5.0e4
"""Time-weighted mean of a pump drawing 80 kW for one step and 40 kW for a step three times as long."""


_NODES: dict[str, dict[str, Any]] = {
    "T1": {"type": "Turbine"},
    "P1": {"type": "Compressor"},
    "cool1": {"type": "SimpleHeatExchanger", "Subtype": "cooler", "set_number": 1},
    "cond1": {"type": "SimpleHeatExchanger", "Subtype": "condenser", "set_number": 1},
    "cond2": {
        "type": "SimpleHeatExchanger",
        "Subtype": "Condenser",
        "set_number": 2,
        "cooling_tower_mode": "dry",
    },
    "dh": {"type": "SimpleHeatExchanger", "Subtype": "heater"},
}
"""A plant with one turbine, one pump, a wet cooler/condenser set, a dry condenser-only set,
and a district-heating exchanger that no formula costs."""

_NODE_DETAIL: dict[str, dict[str, float]] = {
    "T1": {"P": -2.0e6},
    "P1": {"P": 1.5e5},
    "cool1": {"Q": -1.0e6},
    "cond1": {"Q": -4.0e6},
    "cond2": {"Q": -2.5e6},
    "dh": {"Q": -9.0e6},
}
"""Run-mean power and heat duty of each node in ``_NODES`` (W)."""


def _surface() -> SimpleNamespace:
    """The attributes of a ``GraphSurface`` that the economic model reads, with fixed values.

    ``net_output`` is ``GraphSurface``'s own, bound to this stand-in, so the
    pinned net power covers it too.
    """
    surface = SimpleNamespace(
        well_spacing=1000.0,
        pipe_diameter=0.3,
        power_plant={"nodes": _NODES},
        common=SimpleNamespace(surface_temperature=288.15, fluid_name="H2O"),
        approach_temperature=7.0,
        history=SimpleNamespace(
            net_power_W=[1.9e6, 1.7e6],
            net_thermal_W=[0.0, 4.0e5],
            node_history={"T1": {"P": [-2.4e6, -1.8e6]}, "cool1": {"Q": [-1.0e6, -2.0e6]}},
        ),
        time_history=TimeHistory(t_start=[0.0, 1.0], dt=list(_DURATIONS)),
    )
    surface.net_output = lambda basis: GraphSurface.net_output(surface, basis)  # type: ignore[arg-type]
    return surface


# ---------------------------------------------------------------------------
# Drilling, permitting, exploration
# ---------------------------------------------------------------------------


def test_well_section_cost() -> None:
    """One section: ``X_IC*X_PC*PPI_O&G*(a*L^2 + b*d*L + c)`` with the gengeo coefficients."""
    expected = X_IC_WELLS * X_PC_WELLS * PPI_O_AND_G * (0.105 * 3000.0**2 + 1776.0 * 0.2 * 3000.0 + 275_300.0)
    assert _economic()._well_section_cost(3000.0, 0.2) == pytest.approx(expected, rel=_REL)  # noqa: SLF001
    assert _economic()._well_section_cost(3000.0, 0.2) == pytest.approx(6059906.008143321, rel=_REL)  # noqa: SLF001


def test_well_capex_green_field() -> None:
    """Injection and horizontal sections priced one by one; production sections summed and priced once."""
    assert _economic()._compute_well_capex(_drilling()) == pytest.approx(16680330.061717808, rel=_REL)  # noqa: SLF001


def test_well_capex_brown_field_charges_only_production() -> None:
    """A brown field already has its injection and horizontal wells."""
    economic = _economic(project_maturity="brown_field")
    assert economic._compute_well_capex(_drilling()) == pytest.approx(6378848.429624548, rel=_REL)  # noqa: SLF001


def test_split_production_well_pays_one_mobilization() -> None:
    """A production well split in two sections costs the same as one section of the summed length."""
    economic = _economic()
    split = [s for s in _drilling() if s.role is WellRole.PRODUCTION]
    one = [DrillingQuantity(WellRole.PRODUCTION, 3000.0, 0.2, "production")]
    assert economic._compute_well_capex(split) == pytest.approx(economic._compute_well_capex(one), rel=_REL)  # noqa: SLF001


def test_production_sections_with_different_diameters_are_rejected() -> None:
    """The combined production well has one diameter; differing sections raise instead of picking one."""
    drilling = [
        DrillingQuantity(WellRole.PRODUCTION, 2000.0, 0.2, "production"),
        DrillingQuantity(WellRole.PRODUCTION, 1000.0, 0.3, "production"),
    ]
    with pytest.raises(ValueError, match="differing diameters"):
        _economic()._compute_well_capex(drilling)  # noqa: SLF001


def test_asset_group_with_two_roles_is_rejected() -> None:
    """A group is one drilling operation, so it cannot hold an injection and a production section."""
    drilling = [
        DrillingQuantity(WellRole.INJECTION, 2000.0, 0.2, "shared"),
        DrillingQuantity(WellRole.PRODUCTION, 1000.0, 0.2, "shared"),
    ]
    with pytest.raises(ValueError, match="mixes the roles"):
        _economic()._compute_well_capex(drilling)  # noqa: SLF001


@pytest.mark.parametrize(
    ("maturity", "permitting_usd", "exploration_usd"),
    [("green_field", 1478867.3190221873, 881721.0698689962), ("brown_field", 0.0, 0.0)],
)
def test_permitting_and_exploration(maturity: str, permitting_usd: float, exploration_usd: float) -> None:
    """Fixed project-level costs, charged only on a green field."""
    economic = _economic(project_maturity=maturity)
    assert economic._compute_permitting_capex() == pytest.approx(permitting_usd, rel=_REL)  # noqa: SLF001
    assert economic._compute_exploration_capex() == pytest.approx(exploration_usd, rel=_REL)  # noqa: SLF001


# ---------------------------------------------------------------------------
# Surface pipe and plant
# ---------------------------------------------------------------------------


def test_surface_pipe_capex() -> None:
    """One pipe run of length ``well_spacing``."""
    capex = _economic()._compute_surface_pipe_capex(_surface())  # type: ignore[arg-type]  # noqa: SLF001
    assert capex == pytest.approx(895951.2359141181, rel=_REL)


def test_turbine_generator_cost() -> None:
    """Every ``Turbine`` node, sized on the magnitude of its run-mean power."""
    cost = _economic()._turbine_generator_cost(_NODES, _NODE_DETAIL)  # noqa: SLF001
    assert cost == pytest.approx(1145151.5970239313, rel=_REL)


def test_injection_pump_cost() -> None:
    """Every ``Compressor`` node, sized on the magnitude of its run-mean power."""
    cost = _economic()._injection_pump_cost(_NODES, _NODE_DETAIL)  # noqa: SLF001
    assert cost == pytest.approx(115865.207263834, rel=_REL)


def test_cooler_condenser_cost_grouped_by_set() -> None:
    """Coolers and condensers grouped by ``set_number``, wet and dry; other exchangers not costed."""
    cost = _economic()._cooler_condenser_cost(_surface(), _NODES, _NODE_DETAIL)  # type: ignore[arg-type]  # noqa: SLF001
    assert cost == pytest.approx(1497647.227553409, rel=_REL)


def test_surface_plant_capex() -> None:
    """Turbine, pump, and cooler/condenser costs with the equipment and installation markups."""
    capex = _economic()._compute_surface_plant_capex(_surface(), _NODE_DETAIL)  # type: ignore[arg-type]  # noqa: SLF001
    assert capex == pytest.approx(8544282.103810593, rel=_REL)


def test_surface_plant_capex_is_zero_without_node_detail() -> None:
    """Today's behavior without recorded node detail: a plant CAPEX of 0 (design D7 turns this into an error)."""
    assert _economic()._compute_surface_plant_capex(_surface(), {}) == 0.0  # type: ignore[arg-type]  # noqa: SLF001


def test_averaged_node_detail_is_time_weighted() -> None:
    """Each node quantity averaged over the surface's own steps, weighted by step length."""
    averaged = _economic()._averaged_node_detail(_surface())  # type: ignore[arg-type]  # noqa: SLF001
    assert averaged == {
        "T1": {"P": pytest.approx(-1.95e6, rel=_REL)},
        "cool1": {"Q": pytest.approx(-1.75e6, rel=_REL)},
    }


# ---------------------------------------------------------------------------
# Parasitic and net power
# ---------------------------------------------------------------------------


def test_cooling_condenser_parasitic_power() -> None:
    """Per node, heat duty times its BAC power fraction; not grouped by set."""
    power_w = _economic()._cooling_condenser_parasitic_power(_surface(), _NODES, _NODE_DETAIL)  # type: ignore[arg-type]  # noqa: SLF001
    assert power_w == pytest.approx(346712.56171428575, rel=_REL)


def test_production_pump_parasitic_power() -> None:
    """A pumped well reports its pump's draw as the time-weighted mean over its own steps, at no capital cost."""
    well = LumpedProductionWellWithPump.model_construct(
        component_idx=3,
        history=ProductionWellWithPumpHistory(pump_power_watts=[8.0e4, 4.0e4]),
        time_history=TimeHistory(t_start=[0.0, 1.0], dt=list(_DURATIONS)),
    )
    [item] = well.cost_items(SizingBasis.AVERAGE, CostContext())
    assert (item.name, item.category, item.capex_usd) == ("downhole_pump", CostCategory.DRILLING, 0.0)
    assert item.parasitic_power_W == pytest.approx(_PUMP_PARASITIC_W, rel=_REL)


def test_net_power() -> None:
    """Surface net power less cooling and production-pump parasitic power; thermal power as recorded."""
    power_w, thermal_w = _economic()._read_net_power(_surface(), _NODE_DETAIL, _PUMP_PARASITIC_W)  # type: ignore[arg-type]  # noqa: SLF001
    assert power_w == pytest.approx(1353287.4382857142, rel=_REL)
    assert thermal_w == pytest.approx(3.0e5, rel=_REL)


# ---------------------------------------------------------------------------
# Financing and levelized cost
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lifetime", [0.0, -1.0, float("nan"), float("inf")])
def test_solve_rejects_a_lifetime_that_cannot_be_discounted_over(lifetime: float) -> None:
    """A zero, negative, or non-finite lifetime is an error, not a NaN LCOE."""
    with pytest.raises(ValueError, match="lifetime"):
        _economic().solve({}, lifetime)


@pytest.mark.parametrize(
    ("main_product", "lcoe", "specific_investment_cost", "opex"),
    [
        ("electricity", 0.6053466279961136, 33333.333333333336, 2074800.0),
        ("heat", 1.283938743874315, 125000.0, -1034999.9999999998),
    ],
)
def test_levelized_cost_investment_cost_and_opex(
    main_product: str,
    lcoe: float,
    specific_investment_cost: float,
    opex: float,
) -> None:
    """LCOE (or LCOH), CAPEX per kW and net O&M, with the other product as a by-product credit."""
    economic = _economic(main_product=main_product)
    args = (_CAPEX_TOTAL_USD, _NET_POWER_W, _NET_THERMAL_W)
    computed = (
        economic._compute_lcoe(*args, _LIFETIME_YEARS),  # noqa: SLF001
        economic._compute_specific_investment_cost(*args),  # noqa: SLF001
        economic._compute_opex(*args),  # noqa: SLF001
    )
    assert computed == pytest.approx((lcoe, specific_investment_cost, opex), rel=_REL)


@pytest.mark.parametrize(("capex_usd", "net_power_w"), [(0.0, _NET_POWER_W), (_CAPEX_TOTAL_USD, 0.0)])
def test_levelized_cost_is_nan_without_capex_or_output(capex_usd: float, net_power_w: float) -> None:
    """No CAPEX or no main-product output gives NaN, not a meaningless number."""
    assert math.isnan(_economic()._compute_lcoe(capex_usd, net_power_w, _NET_THERMAL_W, _LIFETIME_YEARS))  # noqa: SLF001


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


def _surface_blocks(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return [block for block in cfg.get("components", {}).values() if block.get("type") == "surface"]


@pytest.mark.parametrize(
    "template",
    sorted(_TEMPLATES.rglob("*.yml")),
    ids=lambda path: str(path.relative_to(_TEMPLATES)),
)
def test_every_template_records_node_detail(template: Path) -> None:
    """No template turns node detail off, so raising without it (design D7) changes no golden."""
    cfg = yaml.safe_load(template.read_text(encoding="utf-8"))
    for block in _surface_blocks(cfg):
        assert block.get("record_node_detail", True) is True
