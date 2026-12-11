# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Types shared by the components that report costs and the economic component that combines them."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tango_core.components.well.base import WellRole


class SizingBasis(StrEnum):
    """Which part of a component's run sizes its equipment and its output.

    The economic component passes one basis to every component, and each
    component reads it from its own steps, so components on different time
    grids need no common resampling.
    """

    AVERAGE = "average"
    """Time-weighted mean over the component's steps: each value counts by the length of its step."""
    PEAK = "peak"
    """The value of largest magnitude over the component's steps, sign kept: equipment must handle its
    largest load, however briefly it lasts."""
    LAST_STEP = "last_step"
    """The step last solved, read from the component's ``state`` before the step is accepted.

    For checking that step's net output (``EconomicComponent.check_net_output``), not for
    sizing equipment."""


class StartupPumpSizing(StrEnum):
    """How the power of the pump that starts a thermosiphon's flow is estimated.

    A thermosiphon carries itself once its production leg is hotter, and so
    lighter, than its injection leg. Before then nothing drives the flow, so
    a plant whose flow no production-well pump starts needs a surface pump
    to get it going. That pump has to beat the loop's friction without help
    from buoyancy: wall friction in the wells and the surface pipe, the
    reservoir's Darcy drop, and the plant's passive pressure drops. The
    turbine is bypassed and control valves are open, so neither counts.
    """

    NONE = "none"
    """No startup pump: a ``PumpOrValve`` is priced on its running pump power only."""
    FIRST_STEP_FRICTION = "first_step_friction"
    """The loop's friction at its first step, at the design mass rate, with no help from buoyancy.

    This is a sufficient startup power rather than the least one, and it is
    conservative on purpose, so that a low-fidelity model overstates this
    cost rather than understates it. The run shows that the design flow
    carries itself, so a pump that pushes it against the full friction gets
    the plant going. A slower flow often carries itself too, on far less
    power: the power scales with about the square of the flow when the
    reservoir's Darcy drop dominates. In ``CPG_electric`` the loop carries
    itself at 10% of the design flow, which needs 4 kW against this
    member's 453 kW. Against a start from rest at the design flow it errs
    slightly low, because the first step's production leg is already
    warm."""


class CostCategory(StrEnum):
    """Which capital-cost total in the economic component's state an item counts toward.

    A component of a new kind picks the category of the equipment it
    replaces, so each total keeps its meaning across components. A category
    is added only together with a new total.
    """

    DRILLING = "drilling"
    """Counts toward ``CAPEX_well``: equipment that belongs to a well, such as a downhole pump."""
    SURFACE_PIPE = "surface_pipe"
    """Counts toward ``CAPEX_surface_pipes``: pipe between the wellheads."""
    SURFACE_PLANT = "surface_plant"
    """Counts toward ``CAPEX_surface_plant``: turbines, pumps, heat exchangers, and coolers of the surface plant."""


class OmBasis(StrEnum):
    """Where a cost item's annual operation and maintenance cost comes from.

    Exactly one basis applies to each item, so an item's O&M is never counted
    twice and a figure given for it is never silently ignored.
    """

    CAPEX_FRACTION = "capex_fraction"
    """The project's O&M fraction of the item's capital cost."""
    FIXED = "fixed"
    """The item's own ``fixed_om_usd_per_year``. A value of 0 means the item has no O&M."""


@dataclass(frozen=True)
class CostItem:
    """One piece of equipment's cost, as a component reports it to the economic component.

    Raises:
        ValueError: ``name`` is empty, a number is not finite, or ``om_basis``
            is ``CAPEX_FRACTION`` and ``fixed_om_usd_per_year`` is not 0.
    """

    name: str
    """Unique within the reporting component, e.g. ``"turbine:T1"``. The economic component qualifies it with the
    component's name."""
    category: CostCategory
    """Which capital-cost total the item counts toward."""
    capex_usd: float
    """Installed capital cost ($)."""
    om_basis: OmBasis = OmBasis.CAPEX_FRACTION
    """Where the item's annual O&M comes from."""
    fixed_om_usd_per_year: float = 0.0
    """The item's own annual O&M ($/yr). Used only with ``OmBasis.FIXED``; must be 0 otherwise."""
    parasitic_power_W: float = 0.0  # noqa: N815
    """Electric power the item draws (W), such as cooling fans or a downhole pump; subtracted from net power."""

    def __post_init__(self) -> None:
        """Reject an item whose figures cannot be combined into a cost."""
        if not self.name:
            raise ValueError("A cost item needs a non-empty name.")
        for field_name in ("capex_usd", "fixed_om_usd_per_year", "parasitic_power_W"):
            value = getattr(self, field_name)
            if not math.isfinite(value):
                raise ValueError(f"Cost item {self.name!r}: {field_name} must be finite, got {value!r}.")
        if self.om_basis is OmBasis.CAPEX_FRACTION and self.fixed_om_usd_per_year != 0.0:
            raise ValueError(
                f"Cost item {self.name!r}: fixed_om_usd_per_year is {self.fixed_om_usd_per_year!r}, but om_basis "
                "is CAPEX_FRACTION, which takes O&M as the project's fraction of capex_usd. Use OmBasis.FIXED to "
                "give the item its own O&M.",
            )


@dataclass(frozen=True)
class DrillingQuantity:
    """One drilled well section, reported as quantities for the economic component to price.

    Drilling is priced per asset group rather than per well, because the
    drilling-cost formula is not linear in length: the lengths of one group
    are summed before it is applied.
    """

    role: WellRole
    """What the section is for, which decides the formula that prices it."""
    length_m: float
    """Drilled length (m)."""
    diameter_m: float
    """Inner diameter (m)."""
    asset_group: str
    """The drilling operation the section belongs to. Sections with the same group are priced together."""


@dataclass(frozen=True)
class CostContext:
    """Inputs to a component's costs that the economic component holds, passed to every component.

    Each price defaults to 0, which leaves that equipment at no capital cost.
    """

    hx_area_cost_usd_per_m2: float = 0.0
    """Heat-exchanger cost per m² of area, before the cost index (``a`` in ``PPI_HX*(a*A + b)``)."""
    hx_fixed_cost_usd: float = 0.0
    """Heat-exchanger cost per exchanger priced on area, before the cost index (``b``)."""
    hx_duty_cost_usd_per_W: float = 0.0  # noqa: N815
    """Heat-exchanger cost per W of heat duty, before the cost index (``c`` in ``PPI_HX*c*|Q|``)."""
    loop_friction_loss_Pa: float = 0.0  # noqa: N815
    """Pressure (Pa) a pump must supply to start the circuit's flow, per ``StartupPumpSizing``: the sum of
    every component's ``startup_friction_loss_Pa``. 0 under ``StartupPumpSizing.NONE``, and when a
    production-well pump starts the flow (a component's ``starts_flow``)."""
    startup_pump_power_fraction: float = 1.0
    """Multiplier on the startup power that ``loop_friction_loss_Pa`` gives: 1.0 sizes the startup pump to push the
    design flow against the full loop friction, 0.1 sizes it at a tenth of that power."""


FRICTION_LOSS_QUANTITY = "friction_loss_Pa"
"""Name in a component's ``sizing`` of the pressure (Pa) its flow loses to friction on a step."""


@dataclass
class RunningMean:
    """One quantity's running totals over the accepted steps that reported it: enough for its time-weighted mean.

    While every step has the same length the mean is the plain mean,
    computed as one (``total / count``), exactly as ``time_weighted_mean``
    computes it over a recorded history; otherwise each value counts for
    the length of its step.
    """

    total: float = 0.0
    """Sum of the values."""
    weighted_total: float = 0.0
    """Sum of each value times the length of its step (s)."""
    count: int = 0
    """Number of steps added."""
    duration_s: float = 0.0
    """Summed length of the steps added (s)."""
    first_dt_s: float = 0.0
    """Length of the first step added (s)."""
    uniform: bool = True
    """Whether every step added so far has had the first one's length."""
    first: float = 0.0
    """The first value added."""
    peak: float = 0.0
    """The value of largest magnitude added, sign kept; the first such value on a tie."""

    def add(self, value: float, dt: float) -> None:
        """Add one accepted step's value and the step's length (s)."""
        if self.count == 0:
            self.first_dt_s = dt
            self.first = value
            self.peak = value
        else:
            if dt != self.first_dt_s:
                self.uniform = False
            if abs(value) > abs(self.peak):
                self.peak = value
        self.total += value
        self.weighted_total += value * dt
        self.duration_s += dt
        self.count += 1

    def mean(self) -> float:
        """The time-weighted mean over the steps added, or 0.0 before any."""
        if self.count == 0:
            return 0.0
        if self.uniform:
            return self.total / self.count
        return self.weighted_total / self.duration_s


@dataclass
class SizingAccumulators:
    """Running totals of the quantities a component's costs and output are sized on, over every accepted step.

    Updated on every accepted step whatever the component's
    ``save_interval``, so sizing does not depend on how much of the run is
    recorded. Costs are not accumulated, since they are nonlinear in size:
    the component sizes from these totals, then prices.
    """

    quantities: dict[str, RunningMean] = field(default_factory=dict)
    """One entry per quantity name, created the first time a step reports it."""

    def add(self, values: Mapping[str, float], dt: float) -> None:
        """Add one accepted step: each reported quantity's value, and the step's length (s)."""
        for name, value in values.items():
            self.quantities.setdefault(name, RunningMean()).add(value, dt)

    def mean(self, name: str) -> float:
        """The time-weighted mean of ``name`` over the steps that reported it, or 0.0 if none did."""
        running = self.quantities.get(name)
        return running.mean() if running is not None else 0.0

    def peak(self, name: str) -> float:
        """The value of ``name`` of largest magnitude over the steps that reported it, or 0.0 if none did."""
        running = self.quantities.get(name)
        return running.peak if running is not None else 0.0

    def first(self, name: str) -> float:
        """The value of ``name`` on the first step that reported it, or 0.0 if none did."""
        running = self.quantities.get(name)
        return running.first if running is not None else 0.0
