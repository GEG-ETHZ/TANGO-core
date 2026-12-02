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

    def add(self, value: float, dt: float) -> None:
        """Add one accepted step's value and the step's length (s)."""
        if self.count == 0:
            self.first_dt_s = dt
        elif dt != self.first_dt_s:
            self.uniform = False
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
