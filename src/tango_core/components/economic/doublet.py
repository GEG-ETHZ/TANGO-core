# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

r"""Doublet CAPEX/LCOE economic component for tango.

Combines the costs the components report with the project-level costs into
total CAPEX (wells, permitting, exploration, surface pipes, surface plant)
and a levelized cost (LCOE or LCOH, via ``MainProduct``) for a hydrothermal
DOUBLET: one injection well and one production well (itself possibly split
across several sections, or paired with a horizontal loop segment; see
``_compute_well_capex``), and a surface plant.

What each component costs comes from the component: the plant's equipment
and pipe from the surface's ``cost_items`` (for ``GraphSurface``, the
formulas in ``components/surface/plant_costs.py``), the downhole pumps' power
from the wells' ``cost_items``, and the drilled sections from
``drilling_quantities``. This component prices the drilling (a single fixed
formula, the ``gengeo`` model, see ``_well_section_cost``; its three
coefficients are overridable ``Field``s, its shape is not), and computes
permitting, exploration, the capital recovery factor, O&M, and the
levelized cost.

The drilling, permitting and exploration formulas are genGEO's (see
docs/SOURCES.md#adams2020gengeo), whose code cites no primary source for
them (``.agent/FINDINGS.md`` F29).

Runs exactly once, after every physical timestep completes; see
``EconomicComponent``'s (``base.py``) and ``SystemDirect.finalize()``'s
docstrings for why. Equipment sizing and the LCOE denominator use run means,
each component's time-weighted mean over its own steps, not any single
timestep's value, which would not represent the plant's annual output or
cost basis.

Known scope limits:
- **No production-well-pump "lineshaft" cost add-on.** It would only apply
  when a production pump's average power is negative, which
  ``pump_power_watts`` never is.
- **No well-cost terms for CO2.** The drilling formula is the H2O one
  whatever the fluid.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pydantic import Field

from tango_core.components.economic.base import EconomicComponent
from tango_core.components.surface.base import SurfaceComponent
from tango_core.components.well.base import WellRole
from tango_core.core.constants import W_TO_KW, YEAR_TO_HOUR, YEAR_TO_SECOND
from tango_core.core.costs import (
    CostCategory,
    CostContext,
    CostItem,
    DrillingQuantity,
    OmBasis,
    SizingBasis,
    StartupPumpSizing,
)
from tango_core.core.economic_constants import (
    EXPLORATION_BASE_COST_USD,
    PERMITTING_BASE_COST_USD,
    PPI_O_AND_G,
    PPI_O_AND_G_S,
    PPI_PERMIT,
    X_IC_WELLS,
    X_PC_WELLS,
)
from tango_core.core.errors import NegativeNetPowerError
from tango_core.core.locked_state import LockedState
from tango_core.core.policies import MainProduct, ProjectMaturity
from tango_core.core.state_methods import StateMethods

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tango_core.core.component import FlowComponent

# Default probability of success; not exposed as a tango config field
# since nothing varies it yet.
_DEFAULT_PROBABILITY_OF_SUCCESS: float = 0.95


def _category_capex(items: list[CostItem], category: CostCategory) -> float:
    """Summed ``capex_usd`` of the items of one category ($)."""
    return sum((i.capex_usd for i in items if i.category is category), start=0.0)


def _ls(value: float = 0.0) -> LockedState[float]:
    ls: LockedState[float] = LockedState(value)
    ls.mark_stale()
    return ls


@dataclass(frozen=True)
class EconomicState(StateMethods):
    """Final CAPEX/LCOE result of one ``DoubletEconomicComponent.solve()`` call.

    Computed exactly once (see module docstring) — unlike every other
    component's ``state``, this is never recomputed per-timestep, but still
    uses ``LockedState`` for consistency with the rest of tango's
    write-once-per-solve convention. Deliberately has no ``*History``
    analog (see ``CONTRIBUTING.md``'s ``*State``/``*History`` parity
    commandment for this exception) — ``EconomicComponent`` runs exactly
    once, via ``finalize()``, never through ``record()``.
    """

    CAPEX_well: LockedState[float] = field(default_factory=_ls)
    """Capital cost of the wells ($): the drilling, each asset group priced once and divided by the
    drilling success probability (only production is charged for ``BROWN_FIELD``), plus the
    ``DRILLING`` cost items, such as a downhole pump (whose capital cost is not modeled)."""
    CAPEX_permitting: LockedState[float] = field(default_factory=_ls)
    """Capital cost of permitting ($)."""
    CAPEX_exploration: LockedState[float] = field(default_factory=_ls)
    """Capital cost of exploration ($)."""
    CAPEX_surface_pipes: LockedState[float] = field(default_factory=_ls)
    """Capital cost of the ``SURFACE_PIPE`` cost items ($): for ``GraphSurface``, one run of length
    ``well_spacing`` between the wellheads."""
    CAPEX_surface_plant: LockedState[float] = field(default_factory=_ls)
    """Capital cost of the ``SURFACE_PLANT`` cost items ($): the surface plant's installed equipment."""
    CAPEX_total: LockedState[float] = field(default_factory=_ls)
    """Sum of all CAPEX categories above ($)."""
    net_power_W: LockedState[float] = field(default_factory=_ls)  # noqa: N815
    """Net electric power after parasitic loads, averaged over the time the plant operated,
    up to a shut-in (W)."""
    net_thermal_W: LockedState[float] = field(default_factory=_ls)  # noqa: N815
    """Net thermal power, averaged over the time the plant operated, up to a shut-in (W)."""
    shut_in_time: LockedState[float] = field(default_factory=lambda: _ls(float("inf")))
    """When the plant stopped operating before the end of the run (s); infinite if it never did.
    The start of the sync interval whose check failed, so known to within one interval.
    See ``SystemDirect.run``."""
    operating_fraction: LockedState[float] = field(default_factory=lambda: _ls(1.0))
    """Share of the lifetime the plant operated, 1 without a shut-in (dimensionless); up to one
    sync interval short, like ``shut_in_time``."""
    LCOE: LockedState[float] = field(default_factory=lambda: _ls(float("nan")))
    """Levelized cost of the main product, electricity or heat ($/kWh), over the years the plant
    operated; NaN when undefined. See ``_compute_lcoe``."""
    specific_investment_cost: LockedState[float] = field(default_factory=lambda: _ls(float("nan")))
    """CAPEX_total per unit of main-product power ($/kW) -- see ``_compute_specific_investment_cost``."""
    OPEX: LockedState[float] = field(default_factory=lambda: _ls(float("nan")))
    """Net annual O&M cost ($/yr): the O&M fraction of the CAPEX that takes it, plus the fixed O&M of
    the items that carry their own, less the by-product credit -- see ``_compute_opex``."""


class DoubletEconomicComponent(EconomicComponent):
    """CAPEX + LCOE for a hydrothermal DOUBLET plant — see module docstring for scope."""

    capacity_factor: float = Field(default=0.9, frozen=True)
    """Plant capacity factor (dimensionless fraction)."""
    opex_cost_fraction: float = Field(default=0.045, frozen=True)
    """Base O&M cost as a fraction of CAPEX, before by-product revenue offset."""
    electricity_price: float = Field(default=0.25, frozen=True)
    """By-product electricity price ($/kWh) — used only when main_product is HEAT."""
    heat_price: float = Field(default=0.05, frozen=True)
    """By-product heat price ($/kWh) — used only when main_product is ELECTRICITY."""

    gengeo_quadratic_length_coeff: float = Field(default=0.105, frozen=True)
    """``_well_section_cost``'s ``L^2`` coefficient — economies-of-scale term
    on a well section's own combined depth. GenGEO's default cost basis;
    override from YAML if a different cost basis is needed."""
    gengeo_diameter_length_coeff: float = Field(default=1776.0, frozen=True)
    """``_well_section_cost``'s ``d*L`` coefficient (diameter- and
    length-dependent casing/material cost). GenGEO's default cost basis."""
    gengeo_mobilization_cost_usd: float = Field(default=275_300.0, frozen=True)
    """``_well_section_cost``'s fixed mobilization cost, charged once per
    well SECTION (see ``_compute_well_capex``'s docstring for what counts as
    one section). GenGEO's default cost basis."""

    hx_area_cost_usd_per_m2: float = Field(default=0.0, ge=0.0, frozen=True)
    """Heat-exchanger cost per m² of area, before the cost index, for exchangers with
    ``cost_basis: area`` (``a`` in ``PPI_HX*(a*A + b)``). Defaults to 0: not costed."""
    hx_fixed_cost_usd: float = Field(default=0.0, ge=0.0, frozen=True)
    """Heat-exchanger cost per exchanger with ``cost_basis: area``, before the cost index (``b``).
    Defaults to 0."""
    hx_duty_cost_usd_per_W: float = Field(default=0.0, ge=0.0, frozen=True)  # noqa: N815
    """Heat-exchanger cost per W of heat duty, before the cost index, for exchangers with
    ``cost_basis: duty``, the default (``c`` in ``PPI_HX*c*|Q|``). Defaults to 0: not costed."""
    startup_pump_sizing: StartupPumpSizing = Field(default=StartupPumpSizing.FIRST_STEP_FRICTION, frozen=True)
    """How the pump that starts a thermosiphon's flow is sized (see ``StartupPumpSizing``). Ignored when a
    production-well pump starts the flow."""
    startup_pump_power_fraction: float = Field(default=1.0, gt=0.0, allow_inf_nan=False, frozen=True)
    """Share of the startup power to size the startup pump on (dimensionless). The default, 1.0, sizes it to push
    the design flow against the loop's full friction, which is conservative on purpose: a slower flow often
    carries itself on far less power. 0.1 sizes the pump at a tenth of that power; a value above 1 adds a margin.
    Used only with ``startup_pump_sizing: first_step_friction``; for no startup pump, use ``none``."""

    sizing_basis: SizingBasis = Field(default=SizingBasis.PEAK, frozen=True)
    """Which part of the run sizes the equipment, and so its capital cost (see ``SizingBasis``): ``peak``, the
    largest load each piece of equipment meets, or ``average``, its time-weighted mean. Electricity drawn by
    pumps and fans and the plant's output are energy, so they are always averaged."""

    state: EconomicState = Field(default_factory=EconomicState)
    """Final economic results, computed once after the last timestep."""

    def solve(
        self,
        components: Mapping[str, FlowComponent],
        lifetime: float,
        *,
        operating_fraction: float = 1.0,
        shut_in_time: float = math.inf,
    ) -> None:
        """Compute CAPEX and LCOE from the other components' results.

        Args:
            components: Every flow component in the run, keyed by YAML name.
            lifetime: Project lifetime (s), where the run's time grid ends.
            operating_fraction: Share of the lifetime the plant operated
                before a shut-in, 1 if it ran to the end. The discounting
                runs over that share of the lifetime.
            shut_in_time: When the plant was shut in (s), infinite if it
                ran to the end.

        Raises:
            ValueError: ``lifetime`` is not a positive finite number, or
                ``operating_fraction`` is not in (0, 1].

        """
        if not (math.isfinite(lifetime) and lifetime > 0.0):
            raise ValueError(
                f"The project lifetime must be a positive finite number of seconds, got {lifetime!r}.",
            )
        if not 0.0 < operating_fraction <= 1.0:
            raise ValueError(f"The operating fraction must be in (0, 1], got {operating_fraction!r}.")
        operating_years = operating_fraction * lifetime / YEAR_TO_SECOND
        s = self.state

        drilling = [quantity for c in components.values() for quantity in c.drilling_quantities()]
        context = CostContext(
            hx_area_cost_usd_per_m2=self.hx_area_cost_usd_per_m2,
            hx_fixed_cost_usd=self.hx_fixed_cost_usd,
            hx_duty_cost_usd_per_W=self.hx_duty_cost_usd_per_W,
            loop_friction_loss_Pa=self._loop_friction_loss(components),
            startup_pump_power_fraction=self.startup_pump_power_fraction,
        )
        # Capital cost comes from equipment sized on sizing_basis; parasitic power is energy drawn over the run,
        # so it comes from the same items sized on the average.
        items = [item for c in components.values() for item in c.cost_items(self.sizing_basis, context)]
        averaged = [item for c in components.values() for item in c.cost_items(SizingBasis.AVERAGE, context)]
        surfaces = [c for c in components.values() if isinstance(c, SurfaceComponent)]
        surface = surfaces[0] if surfaces else None

        fraction_items = [i for i in items if i.om_basis is OmBasis.CAPEX_FRACTION]
        drilling_capex = self._compute_well_capex(drilling)
        capex_permitting = self._compute_permitting_capex()
        capex_exploration = self._compute_exploration_capex()
        capex_well = drilling_capex + _category_capex(items, CostCategory.DRILLING)
        capex_pipes = _category_capex(items, CostCategory.SURFACE_PIPE)
        capex_plant = _category_capex(items, CostCategory.SURFACE_PLANT)
        capex_total = capex_well + capex_permitting + capex_exploration + capex_pipes + capex_plant
        # The O&M fraction applies to the project-level CAPEX and to the items that take it (D10);
        # summed in the same order as capex_total, so it equals capex_total when every item does.
        om_capex = (
            drilling_capex
            + _category_capex(fraction_items, CostCategory.DRILLING)
            + capex_permitting
            + capex_exploration
            + _category_capex(fraction_items, CostCategory.SURFACE_PIPE)
            + _category_capex(fraction_items, CostCategory.SURFACE_PLANT)
        )
        fixed_om = sum((i.fixed_om_usd_per_year for i in items if i.om_basis is OmBasis.FIXED), start=0.0)
        parasitic_w = sum((i.parasitic_power_W for i in averaged), start=0.0)

        # Averaged over the accepted steps, which end at a shut-in: the time the plant operated.
        net_power_w, net_thermal_w = self._read_net_power(surface, parasitic_w)
        annual_om = self._compute_opex(capex_total, om_capex, fixed_om, net_power_w, net_thermal_w)

        s.CAPEX_well.update(capex_well)
        s.CAPEX_permitting.update(capex_permitting)
        s.CAPEX_exploration.update(capex_exploration)
        s.CAPEX_surface_pipes.update(capex_pipes)
        s.CAPEX_surface_plant.update(capex_plant)
        s.CAPEX_total.update(capex_total)
        s.net_power_W.update(net_power_w)
        s.net_thermal_W.update(net_thermal_w)
        s.shut_in_time.update(shut_in_time)
        s.operating_fraction.update(operating_fraction)
        s.LCOE.update(self._compute_lcoe(capex_total, annual_om, net_power_w, net_thermal_w, operating_years))
        s.specific_investment_cost.update(
            self._compute_specific_investment_cost(capex_total, net_power_w, net_thermal_w),
        )
        s.OPEX.update(annual_om)

    def check_net_output(self, components: Mapping[str, FlowComponent]) -> None:
        """Raise if the plant's net electric power, after its parasitic loads, is negative in the interval just solved.

        Checked only for ``main_product: electricity``. It is the net power
        ``net_power_W`` averages, for the step last solved
        (``SizingBasis.LAST_STEP``): the surface plant's net power less the
        parasitic power of every component's cost items (cooling-tower fans,
        downhole pumps), which the surface plant's own check
        (``GraphSurface.check_operable``) does not see.

        Args:
            components: Every flow component in the run, keyed by YAML name.

        Raises:
            NegativeNetPowerError: With the surface plant's net power and each parasitic load.
        """
        if self.main_product is not MainProduct.ELECTRICITY:
            return
        net_w, surface_w, loads = self._net_power_now(components)
        if net_w < 0:
            listed = ", ".join(f"{name} {power_w:.1f} W" for name, power_w in loads.items()) or "none"
            raise NegativeNetPowerError(
                f"plant net_power_W={net_w:.1f} W after parasitic loads is negative: surface plant "
                f"{surface_w:.1f} W, less parasitic loads ({listed}) -- the plant consumes more electricity "
                "than it generates.",
            )

    def _net_power_now(
        self,
        components: Mapping[str, FlowComponent],
    ) -> tuple[float, float, dict[str, float]]:
        """``(net, surface plant, parasitic loads by item)`` electric power (W) in the step last solved.

        ``net`` is the surface plant's net power less every parasitic load:
        the sum ``solve`` averages over the run. Loads are keyed
        ``<component>:<item>``; those of 0 W are left out.
        """
        surface = next((c for c in components.values() if isinstance(c, SurfaceComponent)), None)
        if surface is None:
            return 0.0, 0.0, {}
        context = CostContext(startup_pump_power_fraction=self.startup_pump_power_fraction)
        loads = {
            f"{name}:{item.name}": item.parasitic_power_W
            for name, c in components.items()
            for item in c.cost_items(SizingBasis.LAST_STEP, context)
            if item.parasitic_power_W != 0.0
        }
        parasitic_w = sum(loads.values(), start=0.0)
        net_w, _thermal_w = self._read_net_power(surface, parasitic_w, SizingBasis.LAST_STEP)
        return net_w, net_w + parasitic_w, loads

    def _loop_friction_loss(self, components: Mapping[str, FlowComponent]) -> float:
        """The pressure (Pa) a pump must supply to start the circuit's flow, per ``startup_pump_sizing``.

        0 under ``StartupPumpSizing.NONE``, and when any component
        ``starts_flow``: a production-well pump starts the flow itself.
        Otherwise the sum of every component's ``startup_friction_loss_Pa``.
        """
        match self.startup_pump_sizing:
            case StartupPumpSizing.NONE:
                return 0.0
            case StartupPumpSizing.FIRST_STEP_FRICTION:
                if any(c.starts_flow() for c in components.values()):
                    return 0.0
                return sum((c.startup_friction_loss_Pa() for c in components.values()), start=0.0)

    # ------------------------------------------------------------------
    # Wells (gengeo model only — see module docstring's scope-limit list)
    # ------------------------------------------------------------------

    def _well_section_cost(self, length_m: float, diameter_m: float) -> float:
        """One well "section"'s cost via the gengeo formula.

        ``C = X_IC * X_PC * PPI_O&G * (a*L^2 + b*d*L + c)``, where
        ``a``/``b``/``c`` are ``gengeo_quadratic_length_coeff``/
        ``gengeo_diameter_length_coeff``/``gengeo_mobilization_cost_usd``
        (H2O — the CO2-specific ``dC_CO2_well`` add-on is 0 for this fluid).
        genGEO's well-cost model and default coefficients
        (docs/SOURCES.md#adams2020gengeo).
        """
        return (
            X_IC_WELLS
            * X_PC_WELLS
            * PPI_O_AND_G
            * (
                self.gengeo_quadratic_length_coeff * length_m**2
                + self.gengeo_diameter_length_coeff * diameter_m * length_m
                + self.gengeo_mobilization_cost_usd
            )
        )

    def _compute_well_capex(self, drilling: list[DrillingQuantity]) -> float:
        """Drilling CAPEX, each asset group priced once on the summed length of its sections.

        Summing within a group means that a production wellbore represented
        by several sections (e.g. a lower section plus an upper one carrying
        a pump, split for physics or solve-order reasons) pays the formula's
        fixed mobilization term once, not once per section. With the default
        groups (``default_asset_group``), every production section is in one
        group, and each injection and horizontal section (e.g. AGS's
        ``horizontal_well``) is priced on its own: those are separate
        drilling operations, so their own mobilization is correct, not double
        counting.

        Each role's total is divided by the drilling success probability. On
        a ``BROWN_FIELD`` only production is charged: the injection and
        horizontal wells already exist. A circuit with no production section
        pays no production drilling, since there is nothing to drill.
        """
        cost_by_role = dict.fromkeys(WellRole, 0.0)
        for role, length_m, diameter_m in self._drilling_groups(drilling).values():
            if role is not WellRole.PRODUCTION and self.project_maturity == ProjectMaturity.BROWN_FIELD:
                continue
            cost_by_role[role] += self._well_section_cost(length_m, diameter_m)

        cost_inj = cost_by_role[WellRole.INJECTION] / _DEFAULT_PROBABILITY_OF_SUCCESS
        cost_horizontal = cost_by_role[WellRole.HORIZONTAL] / _DEFAULT_PROBABILITY_OF_SUCCESS
        cost_prod = cost_by_role[WellRole.PRODUCTION] / _DEFAULT_PROBABILITY_OF_SUCCESS
        return cost_inj + cost_horizontal + cost_prod

    @staticmethod
    def _drilling_groups(drilling: list[DrillingQuantity]) -> dict[str, tuple[WellRole, float, float]]:
        """Combine the drilled sections of each asset group into one well: its role, total length and diameter.

        Groups keep the order in which their first section is reported.

        Raises:
            ValueError: A group mixes roles, or its sections differ in
                diameter. The cost formula prices a group as one well of one
                diameter, and varying diameter by depth is not modeled yet
                (see ``docs/tango_tasks.md``'s open items), so a difference
                is an error rather than a silently chosen value.
        """
        members: dict[str, list[DrillingQuantity]] = {}
        for quantity in drilling:
            members.setdefault(quantity.asset_group, []).append(quantity)
        groups: dict[str, tuple[WellRole, float, float]] = {}
        for name, sections in members.items():
            roles = {section.role for section in sections}
            if len(roles) > 1:
                raise ValueError(
                    f"Asset group {name!r} mixes the roles {sorted(roles)!r}; a group is one drilling operation of "
                    "one role.",
                )
            diameters = {section.diameter_m for section in sections}
            if len(diameters) > 1:
                raise ValueError(
                    f"Asset group {name!r} has differing diameters {sorted(diameters)!r}; the drilling-cost model "
                    "prices a group as one well of one diameter until multi-segment costing is built (see "
                    "docs/tango_tasks.md's open items).",
                )
            groups[name] = (roles.pop(), sum(section.length_m for section in sections), diameters.pop())
        return groups

    # ------------------------------------------------------------------
    # Permitting / exploration (permitting.py, exploration.py — H2O only)
    # ------------------------------------------------------------------

    def _compute_permitting_capex(self) -> float:
        """``C = X_IC*X_PC*PPI_Permit*665700`` (H2O; 0 for BROWN_FIELD), genGEO's (docs/SOURCES.md#adams2020gengeo)."""
        if self.project_maturity == ProjectMaturity.BROWN_FIELD:
            return 0.0
        return X_IC_WELLS * X_PC_WELLS * PPI_PERMIT * PERMITTING_BASE_COST_USD

    def _compute_exploration_capex(self) -> float:
        """``C = X_IC*X_PC*PPI_O&G-s*508000`` (H2O; 0 for BROWN_FIELD), genGEO's (docs/SOURCES.md#adams2020gengeo)."""
        if self.project_maturity == ProjectMaturity.BROWN_FIELD:
            return 0.0
        return X_IC_WELLS * X_PC_WELLS * PPI_O_AND_G_S * EXPLORATION_BASE_COST_USD

    # ------------------------------------------------------------------
    # LCOE (economic.py:588-634)
    # ------------------------------------------------------------------

    def _read_net_power(
        self,
        surface: SurfaceComponent | None,
        parasitic_w: float,
        basis: SizingBasis = SizingBasis.AVERAGE,
    ) -> tuple[float, float]:
        """Net electric and thermal power (W), run-averaged for ``SizingBasis.AVERAGE``.

        Net electric power is the surface's own net output less the
        parasitic power of every component's cost items: the cooling
        towers' fans and the downhole pumps, which no surface node carries.
        The surface's output (for ``GraphSurface``, the mean of
        ``history.net_power_W``, a per-step sum of signed node
        contributions: turbines positive, surface pumps negative) is already
        net of its own pumps; since the mean is linear, averaging that sum
        equals summing the averaged terms. Each parasitic load is averaged
        over its own component's steps.

        Args:
            surface: The plant, or ``None`` for a run without one (net output 0).
            parasitic_w: Summed ``parasitic_power_W`` of every component's cost items.
            basis: The same basis the cost items were sized on.
        """
        if surface is None:
            return 0.0, 0.0
        output = surface.net_output(basis)
        return output.electric_W - parasitic_w, output.thermal_W

    def _compute_lcoe(
        self,
        capex_total: float,
        annual_om: float,
        net_power_w: float,
        net_thermal_w: float,
        project_years: float,
    ) -> float:
        r"""``(CAPEX*CRF + O&M) / (main_product*W_TO_KW*CF*YEAR_TO_HOUR)``, over the years the plant operated.

        ``CRF = d(1+d)^t / ((1+d)^t - 1)`` is the capital recovery factor:
        the annuity that repays CAPEX at discount rate ``d`` over ``t``
        years. ``t`` is ``project_years``, the time the plant operated: the
        project lifetime, where the run's time grid ends, or the time up to
        a shut-in. ``annual_om``, the net annual O&M from ``_compute_opex``,
        and the main product's power (averaged over the same years) are per
        operating year, so a shut-in plant repays its full CAPEX, and pays
        O&M, over the years it produced, and nothing is charged after it
        stops.

        Guards ``CAPEX <= 0`` and also ``main_power_w <= 0`` → NaN, since a
        negative net power (a real, observed case, ~53/500 designs in the
        Triemli AGS sweep per ``docs/TANGO_vision_and_roadmap/README.md``'s
        "Pump electricity accounting" section) would otherwise silently
        produce a deeply negative "cost" rather than an explicit
        not-a-number, and a negative LCOE doesn't mean anything physically.
        """
        if capex_total <= 0:
            return float("nan")

        main_power_w, _bi_power_w, _bi_price = self._main_and_byproduct_power(net_power_w, net_thermal_w)
        if main_power_w <= 0:
            return float("nan")

        d = self.discount_rate
        t = project_years
        crf = d * (1.0 + d) ** t / ((1.0 + d) ** t - 1.0)
        return (capex_total * crf + annual_om) / (
            main_power_w * W_TO_KW * self.capacity_factor * YEAR_TO_HOUR
        )

    def _main_and_byproduct_power(
        self,
        net_power_w: float,
        net_thermal_w: float,
    ) -> tuple[float, float, float]:
        """``(main_power_w, byproduct_power_w, byproduct_price)`` for ``self.main_product``.

        Shared by ``_compute_lcoe`` and ``_compute_specific_investment_cost``
        so both metrics are computed against the SAME product's power — not
        two independently-guessed choices that could silently drift apart.
        """
        if self.main_product == MainProduct.ELECTRICITY:
            return net_power_w, net_thermal_w, self.heat_price
        return net_thermal_w, net_power_w, self.electricity_price

    def _compute_specific_investment_cost(
        self,
        capex_total: float,
        net_power_w: float,
        net_thermal_w: float,
    ) -> float:
        """``CAPEX_total / (main_product_power * W_TO_KW)`` -- total investment cost per unit power ($/kW).

        Unlike ``_compute_lcoe``, this has no discount rate/OPEX/capacity-factor
        term at all -- it's a simple CAPEX-per-capacity ratio, the metric a
        financing decision typically starts from before levelized-cost
        modeling. Uses the SAME main-product power selection as
        ``_compute_lcoe`` (via ``_main_and_byproduct_power``) so the two
        metrics are directly comparable, not on different bases.

        Same caveat as ``_compute_lcoe``'s own denominator: ``net_power_w``/
        ``net_thermal_w`` are RUN-AVERAGED power (``_read_net_power``), not
        nameplate/rated capacity -- specific investment cost is
        conventionally CAPEX per unit of RATED capacity, so this is a
        deliberate, pragmatic deviation to stay on the same power basis
        LCOE already uses, not an oversight (see this module's own
        docstring for the broader run-averaged-vs-nameplate discussion).
        """
        if capex_total <= 0:
            return float("nan")
        main_power_w, _bi_power_w, _bi_price = self._main_and_byproduct_power(net_power_w, net_thermal_w)
        if main_power_w <= 0:
            return float("nan")
        return capex_total / (main_power_w * W_TO_KW)

    def _compute_opex(
        self,
        capex_total: float,
        om_capex: float,
        fixed_om: float,
        net_power_w: float,
        net_thermal_w: float,
    ) -> float:
        """Net annual O&M cost ($/yr): each item's O&M from its own basis, less the by-product credit (D10).

        ``opex_cost_fraction * om_capex + fixed_om - credit``, where
        ``om_capex`` is the CAPEX the fraction applies to (the project-level
        costs and every ``OmBasis.CAPEX_FRACTION`` item), ``fixed_om`` the
        summed ``fixed_om_usd_per_year`` of the ``OmBasis.FIXED`` items, and
        the credit the by-product's annual revenue. The same figure is the
        O&M term of ``_compute_lcoe``. It can be negative when the by-product
        revenue exceeds the O&M.

        Args:
            capex_total: Total CAPEX ($); with none, the O&M is undefined (NaN).
            om_capex: CAPEX the O&M fraction applies to ($).
            fixed_om: Summed fixed O&M of the ``FIXED`` items ($/yr).
            net_power_w: Run-averaged net electric power (W).
            net_thermal_w: Run-averaged net thermal power (W).
        """
        if capex_total <= 0:
            return float("nan")
        _main_power_w, bi_power_w, bi_price = self._main_and_byproduct_power(net_power_w, net_thermal_w)
        credit = bi_power_w * W_TO_KW * YEAR_TO_HOUR * bi_price
        return self.opex_cost_fraction * om_capex + fixed_om - credit
