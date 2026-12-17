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
from pydantic import ValidationError

from tango_core.components.economic import doublet as economic_module
from tango_core.components.economic.doublet import DoubletEconomicComponent
from tango_core.components.surface.graph import GraphSurface
from tango_core.components.surface.plant_costs import (
    cooling_tower_cost,
    installed_cost,
    pump_cost,
    surface_pipe_cost,
    turbine_generator_cost,
)
from tango_core.components.well.base import WellRole
from tango_core.components.well.lumped import LumpedProductionWellWithPump
from tango_core.core.costs import (
    CostCategory,
    CostContext,
    CostItem,
    DrillingQuantity,
    SizingAccumulators,
    SizingBasis,
)
from tango_core.core.economic_constants import PPI_HX, PPI_O_AND_G, X_IC_WELLS, X_PC_WELLS
from tango_core.core.errors import ConfigError
from tango_core.core.fluid_state import COOLPROP_BACKEND, FluidState
from tango_core.external.module_servers import using_modules
from tango_core.external.modules_file import ModulesFile
from tango_core.workflows.workflow import Workflow

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
_REL = 1e-12
_SOLVER_REL = 1e-8
"""Tolerance for values that come out of a full TESPy and CoolProp solve, which differ by platform.

Their last digits change with the maths libraries, the compiled builds and the dependency
versions: on CI's Linux and Windows runners and on the newest dependencies, the pinned plant
CAPEX and net power differ from the macOS pins by 1e-13 to 6e-11, and the plant CAPEX of
``hydro_direct_heat`` by 1e-9. Its only priced equipment is a 2.8 kW pump, whose power is a small
enthalpy difference (about 56 J/kg on about 4e5 J/kg), so a last-digit change in the enthalpies
becomes a much larger relative change in the power. 1e-8 leaves a factor of 10 over the largest
difference seen, and stays 100 times tighter than the template goldens (1e-6). Values computed
without a solver, such as the pipe CAPEX, agree exactly and use ``_REL``."""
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


def _constant_history(detail: dict[str, dict[str, float]]) -> dict[str, dict[str, list[float]]]:
    """A node history whose run mean is ``detail``: each quantity holds its value on both steps."""
    return {
        node: {quantity: [value, value] for quantity, value in quantities.items()}
        for node, quantities in detail.items()
    }


def _sizing(series: dict[str, list[float]], durations: tuple[float, ...] = _DURATIONS) -> SizingAccumulators:
    """Accumulators fed one step at a time, as ``record_step`` feeds them, from each quantity's per-step values."""
    sizing = SizingAccumulators()
    for step, dt in enumerate(durations):
        sizing.add({name: values[step] for name, values in series.items()}, dt)
    return sizing


def _surface(
    node_history: dict[str, dict[str, list[float]]] | None = None,
    *,
    record_node_detail: bool = True,
    nodes_cfg: dict[str, dict[str, Any]] | None = None,
) -> GraphSurface:
    """A ``GraphSurface`` with ``_NODES`` (or ``nodes_cfg``) and two fixed steps in its sizing accumulators, built without TESPy.

    By default each node's run mean is its ``_NODE_DETAIL`` value.
    """
    nodes = _constant_history(_NODE_DETAIL) if node_history is None else node_history
    series = {
        "net_power_W": [1.9e6, 1.7e6],
        "net_thermal_W": [0.0, 4.0e5],
        **{
            f"node_detail/{node}/{quantity}": values
            for node, quantities in nodes.items()
            for quantity, values in quantities.items()
        },
    }
    return GraphSurface.model_construct(
        well_spacing=1000.0,
        pipe_diameter=0.3,
        power_plant={"nodes": _NODES if nodes_cfg is None else nodes_cfg},
        common=SimpleNamespace(surface_temperature=288.15, fluid_name="H2O"),
        approach_temperature=7.0,
        record_node_detail=record_node_detail,
        sizing=_sizing(series),
    )


def _items(surface: GraphSurface) -> list[CostItem]:
    return surface.cost_items(SizingBasis.AVERAGE, CostContext())


# ---------------------------------------------------------------------------
# Drilling, permitting, exploration
# ---------------------------------------------------------------------------


def test_well_section_cost() -> None:
    """One section: ``X_IC*X_PC*PPI_O&G*(a*L^2 + b*d*L + c)`` with the gengeo coefficients."""
    expected = X_IC_WELLS * X_PC_WELLS * PPI_O_AND_G * (0.105 * 3000.0**2 + 1776.0 * 0.2 * 3000.0 + 275_300.0)
    assert _economic()._well_section_cost(3000.0, 0.2) == pytest.approx(expected, rel=_REL)
    assert _economic()._well_section_cost(3000.0, 0.2) == pytest.approx(6059906.008143321, rel=_REL)


def test_well_capex_green_field() -> None:
    """Injection and horizontal sections priced one by one; production sections summed and priced once."""
    assert _economic()._compute_well_capex(_drilling()) == pytest.approx(16680330.061717808, rel=_REL)


def test_well_capex_brown_field_charges_only_production() -> None:
    """A brown field already has its injection and horizontal wells."""
    economic = _economic(project_maturity="brown_field")
    assert economic._compute_well_capex(_drilling()) == pytest.approx(6378848.429624548, rel=_REL)


@pytest.mark.parametrize("maturity", ["green_field", "brown_field"])
def test_no_production_section_pays_no_production_drilling(maturity: str) -> None:
    """With nothing on the production side to drill, no production mobilization is charged."""
    economic = _economic(project_maturity=maturity)
    without_production = [q for q in _drilling() if q.role is not WellRole.PRODUCTION]
    expected = (
        sum(
            (
                economic._well_section_cost(q.length_m, q.diameter_m)
                for q in without_production
                if maturity == "green_field"
            ),
            start=0.0,
        )
        / economic_module._DEFAULT_PROBABILITY_OF_SUCCESS
    )
    assert economic._compute_well_capex(without_production) == pytest.approx(expected, rel=1e-12)
    assert economic._compute_well_capex([]) == 0.0


def test_split_production_well_pays_one_mobilization() -> None:
    """A production well split in two sections costs the same as one section of the summed length."""
    economic = _economic()
    split = [s for s in _drilling() if s.role is WellRole.PRODUCTION]
    one = [DrillingQuantity(WellRole.PRODUCTION, 3000.0, 0.2, "production")]
    assert economic._compute_well_capex(split) == pytest.approx(economic._compute_well_capex(one), rel=_REL)


def test_production_sections_with_different_diameters_are_rejected() -> None:
    """The combined production well has one diameter; differing sections raise instead of picking one."""
    drilling = [
        DrillingQuantity(WellRole.PRODUCTION, 2000.0, 0.2, "production"),
        DrillingQuantity(WellRole.PRODUCTION, 1000.0, 0.3, "production"),
    ]
    with pytest.raises(ValueError, match="differing diameters"):
        _economic()._compute_well_capex(drilling)


def test_asset_group_with_two_roles_is_rejected() -> None:
    """A group is one drilling operation, so it cannot hold an injection and a production section."""
    drilling = [
        DrillingQuantity(WellRole.INJECTION, 2000.0, 0.2, "shared"),
        DrillingQuantity(WellRole.PRODUCTION, 1000.0, 0.2, "shared"),
    ]
    with pytest.raises(ValueError, match="mixes the roles"):
        _economic()._compute_well_capex(drilling)


@pytest.mark.parametrize(
    ("maturity", "permitting_usd", "exploration_usd"),
    [("green_field", 1478867.3190221873, 881721.0698689962), ("brown_field", 0.0, 0.0)],
)
def test_permitting_and_exploration(maturity: str, permitting_usd: float, exploration_usd: float) -> None:
    """Fixed project-level costs, charged only on a green field."""
    economic = _economic(project_maturity=maturity)
    assert economic._compute_permitting_capex() == pytest.approx(permitting_usd, rel=_REL)
    assert economic._compute_exploration_capex() == pytest.approx(exploration_usd, rel=_REL)


# ---------------------------------------------------------------------------
# Surface pipe and plant
# ---------------------------------------------------------------------------


def test_surface_pipe_capex() -> None:
    """One pipe run of length ``well_spacing``."""
    [pipe] = [item for item in _items(_surface()) if item.category is CostCategory.SURFACE_PIPE]
    assert pipe.name == "surface_pipe"
    assert pipe.capex_usd == pytest.approx(895951.2359141181, rel=_REL)
    assert surface_pipe_cost(1000.0, 0.3) == pytest.approx(895951.2359141181, rel=_REL)


def test_turbine_generator_cost() -> None:
    """Sized on the magnitude of the turbine's run-mean power."""
    assert turbine_generator_cost(-2.0e6) == pytest.approx(1145151.5970239313, rel=_REL)


def test_pump_cost() -> None:
    """Sized on the magnitude of the pump's run-mean power."""
    assert pump_cost(1.5e5) == pytest.approx(115865.207263834, rel=_REL)


def test_cooling_tower_cost_grouped_by_set() -> None:
    """A wet tower with a cooler and a condenser, and a dry tower with a condenser only."""
    wet = cooling_tower_cost(
        1.0e6,
        4.0e6,
        mode="WET",
        design="CLOSED",
        fluid_name="H2O",
        t_ambient=288.15,
        dt_approach=7.0,
    )
    dry = cooling_tower_cost(
        0.0,
        2.5e6,
        mode="DRY",
        design="CLOSED",
        fluid_name="H2O",
        t_ambient=288.15,
        dt_approach=7.0,
    )
    assert wet + dry == pytest.approx(1497647.227553409, rel=_REL)


def test_surface_plant_capex() -> None:
    """Turbine, pump, and one tower per cooler/condenser set, each installed; the heater is not costed."""
    plant = [item for item in _items(_surface()) if item.category is CostCategory.SURFACE_PLANT]
    assert [item.name for item in plant if item.capex_usd] == [
        "turbine:T1",
        "pump:P1",
        "cooling_tower:1",
        "cooling_tower:2",
    ]
    assert sum(item.capex_usd for item in plant) == pytest.approx(8544282.103810593, rel=_REL)


def test_coolers_sharing_a_tower_add_their_duties() -> None:
    """Two coolers in one set size their tower on their summed duty, not on one of them (F31)."""
    nodes = {**_NODES, "cool1b": {"type": "SimpleHeatExchanger", "Subtype": "cooler", "set_number": 1}}
    history = _constant_history({**_NODE_DETAIL, "cool1b": {"Q": -3.0e6}})
    items = _items(_surface(history, nodes_cfg=nodes))
    tower = next(item.capex_usd for item in items if item.name == "cooling_tower:1")
    expected = cooling_tower_cost(
        1.0e6 + 3.0e6,
        4.0e6,
        mode="WET",
        design="CLOSED",
        fluid_name="H2O",
        t_ambient=288.15,
        dt_approach=7.0,
    )
    assert tower == pytest.approx(installed_cost(expected), rel=1e-12)


@pytest.mark.parametrize(
    ("key", "value"),
    [("cooling_tower_mode", "dry"), ("design", "open")],
)
def test_a_tower_set_must_agree_on_mode_and_design(key: str, value: str) -> None:
    """Nodes of one set are one tower, so differing modes or designs are rejected at load, naming the set (F31)."""
    nodes = {
        "cool": {"type": "SimpleHeatExchanger", "Subtype": "cooler", "set_number": 1},
        "cond": {"type": "SimpleHeatExchanger", "Subtype": "condenser", "set_number": 1, key: value},
    }
    with pytest.raises(ConfigError, match=r"set_number 1.*cool .*cond "):
        GraphSurface._check_cooling_tower_sets(nodes)


def test_a_tower_set_that_agrees_after_defaults_loads() -> None:
    """Unset mode and design take their defaults, and case does not matter, so this set is one tower."""
    nodes = {
        "cool": {"type": "SimpleHeatExchanger", "Subtype": "cooler", "set_number": 1},
        "cond": {
            "type": "SimpleHeatExchanger",
            "Subtype": "condenser",
            "set_number": 1,
            "cooling_tower_mode": "wet",
            "design": "CLOSED",
        },
    }
    GraphSurface._check_cooling_tower_sets(nodes)


def test_surface_plant_without_node_detail_is_an_error() -> None:
    """Without node history there is nothing to size the plant on, so costing it raises (design D7)."""
    with pytest.raises(ConfigError, match="record_node_detail"):
        _items(_surface(record_node_detail=False))


def test_node_detail_is_time_weighted() -> None:
    """Each node quantity averaged over the surface's own steps, weighted by step length."""
    surface = _surface({"T1": {"P": [-2.4e6, -1.8e6]}, "cool1": {"Q": [-1.0e6, -2.0e6]}})
    averaged = surface._mean_node_detail(SizingBasis.AVERAGE)
    assert averaged == {
        "T1": {"P": pytest.approx(-1.95e6, rel=_REL)},
        "cool1": {"Q": pytest.approx(-1.75e6, rel=_REL)},
    }


# ---------------------------------------------------------------------------
# Parasitic and net power
# ---------------------------------------------------------------------------


_COOLING_PARASITIC_W = 346712.56171428575
"""Cooling-tower fan power of ``_surface()``'s coolers and condensers."""


def test_cooling_condenser_parasitic_power() -> None:
    """Per node, heat duty times its BAC power fraction; not grouped by set."""
    fans = [item for item in _items(_surface()) if item.name.startswith("cooling_fans:")]
    assert [item.name for item in fans] == ["cooling_fans:cool1", "cooling_fans:cond1", "cooling_fans:cond2"]
    assert all(item.capex_usd == 0.0 for item in fans)
    assert sum(item.parasitic_power_W for item in fans) == pytest.approx(_COOLING_PARASITIC_W, rel=_REL)


def test_production_pump_parasitic_power() -> None:
    """A pumped well reports its pump's draw as the time-weighted mean over its own steps, at no capital cost."""
    well = LumpedProductionWellWithPump.model_construct(
        component_idx=3,
        sizing=_sizing({"pump_power_watts": [8.0e4, 4.0e4]}),
    )
    [item] = well.cost_items(SizingBasis.AVERAGE, CostContext())
    assert (item.name, item.category, item.capex_usd) == ("downhole_pump", CostCategory.DRILLING, 0.0)
    assert item.parasitic_power_W == pytest.approx(_PUMP_PARASITIC_W, rel=_REL)


def test_net_power() -> None:
    """Surface net power less cooling and production-pump parasitic power; thermal power as recorded."""
    parasitic_w = _COOLING_PARASITIC_W + _PUMP_PARASITIC_W
    power_w, thermal_w = _economic()._read_net_power(_surface(), parasitic_w)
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
    power = (_NET_POWER_W, _NET_THERMAL_W)
    # Every cost takes the O&M fraction, so the fraction applies to the whole CAPEX and there is no fixed O&M.
    annual_om = economic._compute_opex(_CAPEX_TOTAL_USD, _CAPEX_TOTAL_USD, 0.0, *power)
    computed = (
        economic._compute_lcoe(_CAPEX_TOTAL_USD, annual_om, *power, _LIFETIME_YEARS),
        economic._compute_specific_investment_cost(_CAPEX_TOTAL_USD, *power),
        annual_om,
    )
    assert computed == pytest.approx((lcoe, specific_investment_cost, opex), rel=_REL)


@pytest.mark.parametrize(("capex_usd", "net_power_w"), [(0.0, _NET_POWER_W), (_CAPEX_TOTAL_USD, 0.0)])
def test_levelized_cost_is_nan_without_capex_or_output(capex_usd: float, net_power_w: float) -> None:
    """No CAPEX or no main-product output gives NaN, not a meaningless number."""
    lcoe = _economic()._compute_lcoe(capex_usd, 0.0, net_power_w, _NET_THERMAL_W, _LIFETIME_YEARS)
    assert math.isnan(lcoe)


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


_SURFACE_COST_PINS: dict[str, tuple[float, float, float]] = {
    "AGS_ORC_electric.yml": (3661293.126234985, 4790623.904229016, 1766720.922807163),
    "AGS_ORC_electric_grouped_subsurface.yml": (1489955.9519678196, 4080173.2473337655, 526748.4987871533),
    # The RAFT module's loop friction is worked out at the loop's one mass rate, not RAFT's
    # per-element rates, which stray from it within RAFT's solver tolerance: the plant CAPEX
    # moved by 2.7e-8 relative when RaftWrapper became the external variant.
    "AGS_ORC_electric_raft.yml": (2414101.458346433, 4080173.2473337655, 1059701.2471270403),
    "AGS_direct_heat.yml": (15188.746685157843, 4790623.904229016, 0.0),
    "CO2_AGS_ORC_electric.yml": (2440823.721918928, 8384626.710651917, 987314.649341166),
    "CO2_AGS_direct_heat.yml": (1126846.834616096, 6777594.027208533, 0.0),
    "CO2_AGS_electric.yml": (7478242.287114186, 8547450.250493165, 2409147.817948526),
    "CO2_EGS_ORC_electric.yml": (4083843.204185466, 173713.71418808607, 1128644.7647299187),
    "CO2_EGS_direct_heat.yml": (1026283.2583489745, 150105.70808680696, -24372.029590703074),
    "CO2_EGS_electric.yml": (13144321.906930175, 193489.99273778815, 3333290.1099978373),
    "CPG_direct_heat.yml": (3224704.2231143215, 628412.7418120608, -104082.61894184412),
    "CPG_electric.yml": (8269550.988603442, 1072395.9234325432, 1392986.420126196),
    "EGS_direct_heat.yml": (0.0, 92356.29405196472, -683832.2655408602),
    "EGS_electric.yml": (14015683.155187069, 91261.38537556276, 4187949.464175604),
    "hydro_ORC_electric.yml": (9796105.963757006, 653872.757526172, 7384122.015053317),
    "hydro_df_electric.yml": (23223551.116622478, 423371.3875362393, 7954866.10593522),
    "hydro_direct_heat.yml": (28975.87419921746, 447722.2540509238, -1762537.2841970122),
    "hydro_sf_electric.yml": (18824445.48280144, 425056.11794900475, 6658739.119423182),
    "hydro_sf_electric_5spot.yml": (4568811.156414252, 961560.8286216573, 2241036.3102258565),
}
"""Each template's ``CAPEX_surface_plant``, ``CAPEX_surface_pipes`` and ``net_power_W`` on a two-step run.

A refactor of the cost code leaves every value unchanged; a change to the cost model changes the values
it affects here, together with those templates' LCOE goldens in ``tests/regtest/test_templates.py``."""
_LOOP_FRICTION_PINS: dict[str, float] = {
    "AGS_ORC_electric.yml": 725599.7593719503,
    "AGS_ORC_electric_grouped_subsurface.yml": 78261.92701800863,
    "AGS_ORC_electric_raft.yml": 79452.19422641737,  # at the loop's one mass rate: 3.9e-6 below RAFT's own
    "AGS_direct_heat.yml": 155690.51128070446,
    "CO2_AGS_ORC_electric.yml": 327839.5240323699,
    "CO2_AGS_direct_heat.yml": 4818392.201954399,
    "CO2_AGS_electric.yml": 280109.2217650482,
    "CO2_EGS_ORC_electric.yml": 1433170.5913813165,
    "CO2_EGS_direct_heat.yml": 1204743.8565885301,
    "CO2_EGS_electric.yml": 8111022.008081335,
    "CPG_direct_heat.yml": 1805944.1639914345,
    "CPG_electric.yml": 1823516.5941740319,
    "EGS_direct_heat.yml": 0.0,
    "EGS_electric.yml": 0.0,
    "hydro_ORC_electric.yml": 0.0,
    "hydro_df_electric.yml": 0.0,
    "hydro_direct_heat.yml": 0.0,
    "hydro_sf_electric.yml": 0.0,
    "hydro_sf_electric_5spot.yml": 0.0,
}
"""Each template's ``loop_friction_loss_Pa``: what a pump must supply to start its flow, from its first step.

0 for the templates whose production well has a pump, which starts the flow. The others are
thermosiphons; for those with numerical wells, each value matches a reconstruction from the first
step's cell profiles and the plant's connection pressures to within 3e-15."""
_NEEDS_RAFT = {"AGS_ORC_electric_raft.yml"}


@pytest.mark.parametrize(
    "template",
    [
        pytest.param(name, marks=pytest.mark.slow if name in _NEEDS_RAFT else (), id=name)
        for name in _SURFACE_COST_PINS
    ],
)
def test_template_surface_costs_are_unchanged(template: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The surface's cost items give each template the plant and pipe CAPEX and net power it had before.

    The run also gives each template's loop friction, the pressure a startup pump must supply.
    """
    if template in _NEEDS_RAFT:
        pytest.importorskip("geg_raft")
    cfg = yaml.safe_load((_TEMPLATES / template).read_text(encoding="utf-8"))
    cfg["sim_config"]["num_tsteps"] = 2
    # The checkout's modules file gives RAFT's template folder relative to the repository root.
    monkeypatch.chdir(_TEMPLATES.parent)
    with using_modules(ModulesFile.from_file(_TEMPLATES.parent / "modules" / "modules.yml")):
        wf = Workflow(cfg)
        wf.run()
    economic = wf._economic
    assert isinstance(economic, DoubletEconomicComponent)
    s = economic.state
    computed = (
        s.CAPEX_surface_plant.get_fresh(),
        s.CAPEX_surface_pipes.get_fresh(),
        s.net_power_W.get_fresh(),
    )
    assert computed == pytest.approx(_SURFACE_COST_PINS[template], rel=_SOLVER_REL, abs=1e-6)
    loop_friction = economic._loop_friction_loss(wf._orchestrator.components)
    assert loop_friction == pytest.approx(_LOOP_FRICTION_PINS[template], rel=_SOLVER_REL, abs=1e-6)


_PLANT_NODES: dict[str, dict[str, Any]] = {
    "inlet": {"type": "Source"},
    "hx": {"type": "HeatExchanger"},
    "turbine": {"type": "Turbine"},
    "cooler": {"type": "SimpleHeatExchanger"},
    "pov": {"type": "PumpOrValve"},
    "outlet": {"type": "Sink"},
    "closer": {"type": "CycleCloser"},
}
_PLANT_EDGES: dict[str, dict[str, Any]] = {
    "1": {"source": "inlet", "target": "hx", "target_port": "in1"},
    "2": {"source": "hx", "source_port": "out1", "target": "turbine"},
    "3": {"source": "turbine", "target": "cooler"},
    "4": {"source": "cooler", "target": "pov"},
    "5": {"source": "pov", "target": "outlet"},
    "6": {"source": "closer", "target": "hx", "target_port": "in2"},
    "7": {"source": "hx", "source_port": "out2", "target": "closer"},
}
_FIRST_STEP_PRESSURES: dict[str, float] = {
    "inlet": 7.0e6,
    "hx:out1": 6.9e6,
    "turbine": 3.0e6,
    "cooler": 2.95e6,
    "pov": 5.0e5,
    "hx:out2": 2.0e6,
    "closer": 2.1e6,
}
_FIRST_STEP_PIPE_FRICTION_PA = 5.0e3


_POV_INLET_MASS_RATE = 30.0
"""Mass rate (kg/s) into the pump-or-valve at the first step, from the cooler."""
_POV_INLET_ENTHALPY = 2.0e5
"""Specific enthalpy (J/kg) into the pump-or-valve at the first step: liquid water."""


def _plant(
    edges: dict[str, dict[str, Any]],
    nodes: dict[str, dict[str, Any]] = _PLANT_NODES,
    *,
    record_node_detail: bool = True,
    pump_mode_power_w: float | None = None,
) -> GraphSurface:
    """A plant with first-step connection pressures ``_FIRST_STEP_PRESSURES``, and 10% higher ones on step two.

    The pump-or-valve resolves to a valve on both steps, unless ``pump_mode_power_w`` is its pump power on both.
    """
    series = {
        "net_power_W": [1.0e6, 1.0e6],
        "net_thermal_W": [0.0, 0.0],
        "pipe_friction_loss_Pa": [_FIRST_STEP_PIPE_FRICTION_PA, 1.1 * _FIRST_STEP_PIPE_FRICTION_PA],
        **{f"node_detail/{key}/p": [p, 1.1 * p] for key, p in _FIRST_STEP_PRESSURES.items()},
        "node_detail/cooler/m": [_POV_INLET_MASS_RATE, 1.1 * _POV_INLET_MASS_RATE],
        "node_detail/cooler/h": [_POV_INLET_ENTHALPY, 1.1 * _POV_INLET_ENTHALPY],
    }
    if pump_mode_power_w is not None:
        series["node_detail/pov/P"] = [pump_mode_power_w, pump_mode_power_w]
    return GraphSurface.model_construct(
        power_plant={"nodes": nodes, "edges": edges},
        record_node_detail=record_node_detail,
        sizing=_sizing(series),
        well_spacing=1000.0,
        pipe_diameter=0.3,
        approach_temperature=7.0,
        common=SimpleNamespace(
            surface_temperature=288.15,
            fluid_name="H2O",
            coolprop_backend=COOLPROP_BACKEND,
        ),
    )


_POV_EFFICIENCY = 0.75
_PUMPED_PLANT_NODES = {**_PLANT_NODES, "pov": {"type": "PumpOrValve", "efficiency": _POV_EFFICIENCY}}
_LOOP_FRICTION_PA = 2.0e6


def _pov_capex(plant: GraphSurface, loop_friction_pa: float) -> float:
    items = plant.cost_items(SizingBasis.AVERAGE, CostContext(loop_friction_loss_Pa=loop_friction_pa))
    return next(item.capex_usd for item in items if item.name == "pump:pov")


def _startup_power_w() -> float:
    """``Δp × ṁ / ρ_in / η`` at the pump-or-valve's first-step inlet state."""
    rho_in = FluidState.with_HP(
        "H2O",
        _POV_INLET_ENTHALPY,
        _FIRST_STEP_PRESSURES["cooler"],
        COOLPROP_BACKEND,
    ).rho
    return _LOOP_FRICTION_PA * _POV_INLET_MASS_RATE / rho_in / _POV_EFFICIENCY


def test_a_thermosiphon_that_never_pumps_buys_a_startup_pump() -> None:
    """A pump-or-valve that is a valve on every step is priced on the power to push its first-step flow."""
    plant = _plant(_PLANT_EDGES, _PUMPED_PLANT_NODES)
    assert _pov_capex(plant, _LOOP_FRICTION_PA) == pytest.approx(
        installed_cost(pump_cost(_startup_power_w())),
        rel=1e-12,
    )
    assert _pov_capex(plant, _LOOP_FRICTION_PA) > 0.0


@pytest.mark.parametrize("ratio", [0.5, 2.0])
def test_pump_or_valve_is_priced_on_the_larger_power(ratio: float) -> None:
    """Running and startup power each size the pump when they are the larger."""
    running_w = ratio * _startup_power_w()
    plant = _plant(_PLANT_EDGES, _PUMPED_PLANT_NODES, pump_mode_power_w=running_w)
    expected_w = max(running_w, _startup_power_w())
    assert _pov_capex(plant, _LOOP_FRICTION_PA) == pytest.approx(
        installed_cost(pump_cost(expected_w)),
        rel=1e-12,
    )


@pytest.mark.parametrize("fraction", [0.1, 1.5])
def test_startup_power_fraction_scales_the_startup_power(fraction: float) -> None:
    """The startup pump is sized on the given share of the power to push the first-step flow."""
    plant = _plant(_PLANT_EDGES, _PUMPED_PLANT_NODES)
    context = CostContext(loop_friction_loss_Pa=_LOOP_FRICTION_PA, startup_pump_power_fraction=fraction)
    capex = next(i.capex_usd for i in plant.cost_items(SizingBasis.AVERAGE, context) if i.name == "pump:pov")
    assert capex == pytest.approx(installed_cost(pump_cost(fraction * _startup_power_w())), rel=1e-12)


def test_startup_power_fraction_does_not_scale_the_running_power() -> None:
    """A pump that runs harder than the scaled startup power is still priced on its running power."""
    running_w = 0.5 * _startup_power_w()
    plant = _plant(_PLANT_EDGES, _PUMPED_PLANT_NODES, pump_mode_power_w=running_w)
    context = CostContext(loop_friction_loss_Pa=_LOOP_FRICTION_PA, startup_pump_power_fraction=0.1)
    capex = next(i.capex_usd for i in plant.cost_items(SizingBasis.AVERAGE, context) if i.name == "pump:pov")
    assert capex == pytest.approx(installed_cost(pump_cost(running_w)), rel=1e-12)


@pytest.mark.parametrize("fraction", [0.0, -0.5, float("inf"), float("nan")])
def test_startup_power_fraction_must_be_positive_and_finite(fraction: float) -> None:
    """A share of 0 or below, or not finite, is rejected; ``startup_pump_sizing: none`` is how to drop the pump."""
    with pytest.raises(ValidationError, match="startup_pump_power_fraction"):
        _economic(startup_pump_power_fraction=fraction)


def test_economic_component_passes_its_startup_power_fraction_on() -> None:
    """The economic config's share reaches every component's cost items through the cost context."""
    seen: list[CostContext] = []

    class _Recorder:
        def drilling_quantities(self) -> list[Any]:
            return []

        def cost_items(self, basis: SizingBasis, context: CostContext) -> list[Any]:
            seen.append(context)
            return []

        def starts_flow(self) -> bool:
            return True

    _economic(startup_pump_power_fraction=0.25).solve({"c": _Recorder()}, lifetime=3.1536e7)  # ty: ignore[invalid-argument-type]
    assert seen
    assert seen[0].startup_pump_power_fraction == 0.25


def test_without_loop_friction_only_the_running_power_counts() -> None:
    """With no friction to beat (a production-well pump starts the flow), a valve-only pump-or-valve costs 0."""
    assert _pov_capex(_plant(_PLANT_EDGES, _PUMPED_PLANT_NODES), 0.0) == 0.0


def test_startup_pump_needs_an_efficiency() -> None:
    """A startup power needs the pump's efficiency, so a pump-or-valve without one is an error, not a guess."""
    with pytest.raises(ConfigError, match="efficiency"):
        _pov_capex(_plant(_PLANT_EDGES), _LOOP_FRICTION_PA)


def test_startup_friction_counts_passive_drops_on_the_geofluid_path() -> None:
    """The pipe's friction and each passive node's drop on the geofluid's path, at the first step.

    The exchanger counts its geofluid side only, and the turbine and the pump-or-valve are left out.
    """
    expected = _FIRST_STEP_PIPE_FRICTION_PA + (7.0e6 - 6.9e6) + (3.0e6 - 2.95e6)
    assert _plant(_PLANT_EDGES).startup_friction_loss_Pa() == pytest.approx(expected, rel=1e-12)


def test_startup_friction_leaves_out_a_fixed_outlet_pressure() -> None:
    """A node whose ``p_out_megapascals`` sets the geofluid's outlet pressure drops by what the config sets, not by friction."""
    nodes = {
        **_PLANT_NODES,
        "hx": {"type": "HeatExchanger", "p_out_megapascals": 6.9},
        "cooler": {"type": "SimpleHeatExchanger", "p_out_megapascals": 2.95},
    }
    assert _plant(_PLANT_EDGES, nodes).startup_friction_loss_Pa() == pytest.approx(
        _FIRST_STEP_PIPE_FRICTION_PA,
        rel=1e-12,
    )


def test_startup_friction_counts_an_exchanger_whose_fixed_outlet_is_the_other_side() -> None:
    """``p_out_megapascals`` fixes an exchanger's first outgoing edge; on the secondary side, the geofluid's drop still counts."""
    nodes = {**_PLANT_NODES, "hx": {"type": "HeatExchanger", "p_out_megapascals": 2.0}}
    edges = {"7": _PLANT_EDGES["7"], **{key: edge for key, edge in _PLANT_EDGES.items() if key != "7"}}
    expected = _FIRST_STEP_PIPE_FRICTION_PA + (7.0e6 - 6.9e6) + (3.0e6 - 2.95e6)
    assert _plant(edges, nodes).startup_friction_loss_Pa() == pytest.approx(expected, rel=1e-12)


def test_startup_friction_needs_node_detail() -> None:
    """Without node pressures there is nothing to sum, which is an error rather than a startup pump of 0."""
    with pytest.raises(ConfigError, match="record_node_detail"):
        _plant(_PLANT_EDGES, record_node_detail=False).startup_friction_loss_Pa()


def test_startup_friction_rejects_a_path_that_splits() -> None:
    """A separator splits the geofluid's path, which then has no single sum of pressure drops."""
    nodes = {**_PLANT_NODES, "sep": {"type": "DropletSeparator"}}
    edges = {
        "1": {"source": "inlet", "target": "sep"},
        "2": {"source": "sep", "source_port": "out1", "target": "outlet"},
        "3": {"source": "sep", "source_port": "out2", "target": "turbine"},
    }
    with pytest.raises(ConfigError, match="splits at 'sep'"):
        _plant(edges, nodes).startup_friction_loss_Pa()


def test_startup_friction_rejects_a_path_another_stream_joins() -> None:
    """A stream joining the geofluid's path changes its flow, so its drops no longer add up along one chain."""
    nodes = {**_PLANT_NODES, "mix": {"type": "Merge"}, "makeup": {"type": "Source"}}
    edges = {
        "1": {"source": "inlet", "target": "mix", "target_port": "in1"},
        "2": {"source": "makeup", "target": "mix", "target_port": "in2"},
        "3": {"source": "mix", "target": "outlet"},
    }
    with pytest.raises(ConfigError, match="joins it at 'mix'"):
        _plant(edges, nodes).startup_friction_loss_Pa()


def _with_tower_design(template: str, node: str, design: str) -> dict[str, Any]:
    cfg: dict[str, Any] = yaml.safe_load((_TEMPLATES / template).read_text(encoding="utf-8"))
    cfg["components"]["surface"]["power_plant"]["nodes"][node]["design"] = design
    return cfg


def test_co2_plant_with_an_open_tower_is_rejected_at_load() -> None:
    """The cost model has no open tower for CO2, so the config fails when it loads, naming the node (D15)."""
    cfg = _with_tower_design("CPG_direct_heat.yml", "injection_cooler", "open")
    with pytest.raises(ConfigError, match=r"injection_cooler.*intermediate condenser.*design: CLOSED"):
        Workflow(cfg)


def test_water_plant_with_an_open_tower_loads() -> None:
    """Water has an open-tower coefficient, so the same change on a water plant is accepted."""
    Workflow(_with_tower_design("EGS_electric.yml", "condenser", "open"))


# ---------------------------------------------------------------------------
# Heat exchangers (design D14)
# ---------------------------------------------------------------------------


def test_heat_exchanger_priced_on_duty() -> None:
    """An exchanger that is not a cooler or condenser is priced on its heat duty, installed like other equipment."""
    cost_per_w = 0.02
    items = _surface().cost_items(SizingBasis.AVERAGE, CostContext(hx_duty_cost_usd_per_W=cost_per_w))
    [heater] = [item for item in items if item.name == "heat_exchanger:dh"]
    assert heater.category is CostCategory.SURFACE_PLANT
    assert heater.capex_usd == pytest.approx(installed_cost(PPI_HX * cost_per_w * 9.0e6), rel=_REL)
    assert not [
        item for item in items if item.name.startswith("heat_exchanger:") and item.name != "heat_exchanger:dh"
    ]


def _orc_with(node: str, **settings: object) -> dict[str, Any]:
    cfg: dict[str, Any] = yaml.safe_load((_TEMPLATES / "hydro_ORC_electric.yml").read_text(encoding="utf-8"))
    cfg["sim_config"]["num_tsteps"] = 2
    cfg["components"]["surface"]["power_plant"]["nodes"][node].update(settings)
    return cfg


def test_every_exchanger_reports_an_item_at_no_cost_by_default() -> None:
    """With the default prices each exchanger is a cost item of 0, so the plant CAPEX is unchanged."""
    wf = Workflow(_orc_with("evaporator"))
    wf.run()
    surface = wf._orchestrator.components["surface"]
    assert isinstance(surface, GraphSurface)
    exchangers = [item for item in _items(surface) if item.name.startswith("heat_exchanger:")]
    assert [item.name for item in exchangers] == [
        "heat_exchanger:evaporator",
        "heat_exchanger:preheater",
        "heat_exchanger:orc_desuperheater",
        "heat_exchanger:orc_condenser",
    ]
    assert all(item.capex_usd == 0.0 for item in exchangers)


def test_heat_exchanger_priced_on_area() -> None:
    """``cost_basis: area`` records TESPy's kA and prices the area ``kA / U``; the economic CAPEX includes it."""
    u_w_per_m2k = 800.0
    cfg = _orc_with("evaporator", cost_basis="area", overall_heat_transfer_coefficient_W_per_m2K=u_w_per_m2k)
    cfg["economic"].update(hx_area_cost_usd_per_m2=300.0, hx_fixed_cost_usd=1.0e4)
    wf = Workflow(cfg)
    wf.run()
    surface = wf._orchestrator.components["surface"]
    assert isinstance(surface, GraphSurface)
    ka = surface._mean_node_detail(SizingBasis.AVERAGE)["evaporator"]["kA"]
    assert ka > 0.0
    expected = installed_cost(PPI_HX * (300.0 * ka / u_w_per_m2k + 1.0e4))
    economic = wf._economic
    assert isinstance(economic, DoubletEconomicComponent)
    assert economic.state.CAPEX_surface_plant.get_fresh() == pytest.approx(
        _SURFACE_COST_PINS["hydro_ORC_electric.yml"][0] + expected,
        rel=_REL,
    )


@pytest.mark.parametrize(
    ("node", "settings", "match"),
    [
        (
            "orc_desuperheater",
            {"cost_basis": "area", "overall_heat_transfer_coefficient_W_per_m2K": 800.0},
            "needs a HeatExchanger",
        ),
        ("evaporator", {"cost_basis": "area"}, "positive number"),
        (
            "evaporator",
            {"cost_basis": "area", "overall_heat_transfer_coefficient_W_per_m2K": 0.0},
            "positive number",
        ),
        (
            "evaporator",
            {"overall_heat_transfer_coefficient_W_per_m2K": 800.0},
            "read only with cost_basis: area",
        ),
        ("evaporator", {"cost_basis": "volume"}, "must be one of"),
        ("orc_turbine", {"cost_basis": "duty"}, "apply only to a HeatExchanger"),
    ],
)
def test_heat_exchanger_cost_basis_is_checked_at_load(
    node: str,
    settings: dict[str, object],
    match: str,
) -> None:
    """An exchanger cost basis that cannot be priced fails when the config loads, naming the node."""
    with pytest.raises(ConfigError, match=rf"{node}.*{match}"):
        Workflow(_orc_with(node, **settings))


# ---------------------------------------------------------------------------
# Sizing does not depend on what is recorded (design D13)
# ---------------------------------------------------------------------------


def _costs_with_save_interval(save_interval: int | None) -> tuple[dict[str, list[CostItem]], dict[str, Any]]:
    """``EGS_electric`` (a turbine, a condenser, a pumped production well) over 6 steps, every component
    recording at ``save_interval``: each component's cost items, and the economic results.
    """
    cfg = yaml.safe_load((_TEMPLATES / "EGS_electric.yml").read_text(encoding="utf-8"))
    cfg["sim_config"]["num_tsteps"] = 6
    # Above the template's production wellhead pressure (4.4 MPa in year 1), so the downhole pump runs.
    cfg["sim_config"]["target_extraction_pressure"] = 5_000_000
    for block in cfg["components"].values():
        block["save_interval"] = save_interval
    wf = Workflow(cfg)
    wf.run()
    components = wf._orchestrator.components
    items = {name: c.cost_items(SizingBasis.AVERAGE, CostContext()) for name, c in components.items()}
    return items, wf.to_dict()["economic"]["state"]


@pytest.mark.parametrize("save_interval", [3, None])
def test_recording_less_of_the_run_does_not_change_costs(save_interval: int | None) -> None:
    """Every cost item and economic result is the same at ``save_interval: 3`` or ``None`` as at 1."""
    items, economic = _costs_with_save_interval(save_interval)
    reference_items, reference_economic = _costs_with_save_interval(1)
    assert items == reference_items
    assert economic == reference_economic
    assert any(item.parasitic_power_W > 0.0 for item in items["production_well_upper"])
