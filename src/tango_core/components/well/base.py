# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Abstract base for well components in tango, and the roles their drilled sections are priced by."""

from __future__ import annotations

import enum
from abc import abstractmethod
from typing import TYPE_CHECKING

from pydantic import Field, PositiveFloat

from tango_core.core.component import FlowComponent
from tango_core.core.constants import GRAVITY
from tango_core.core.costs import (
    FRICTION_LOSS_QUANTITY,
    CostCategory,
    CostItem,
    DrillingQuantity,
    SizingBasis,
)
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import TimeStep

if TYPE_CHECKING:
    from tango_core.core.costs import CostContext

HORIZONTAL_ANGLE_DEG: float = 90.0
"""``angle_from_vert_deg`` of a horizontal well (0 = straight down, 180 =
straight up -- see components/well/numerical.py's module docstring)."""


class WellRole(enum.StrEnum):
    """What a drilled well section is for, which decides how the economic model costs it."""

    INJECTION = "injection"
    HORIZONTAL = "horizontal"
    """A horizontal section (e.g. an AGS loop's lateral): a separate drilling
    operation, costed on its own."""
    PRODUCTION = "production"
    """A vertical production section. Several of them may make up one physical
    wellbore (e.g. a lower section plus an upper one carrying a pump)."""


PRODUCTION_ASSET_GROUP = "production"
"""The asset group of every vertical production section: the sections of one
production wellbore are drilled as one operation, so they pay one mobilization."""


def default_asset_group(role: WellRole, component_idx: int) -> str:
    """The asset group a section is priced in unless a config names one.

    Every production section shares ``PRODUCTION_ASSET_GROUP``. An injection or
    horizontal section is a separate drilling operation, so it gets a group of
    its own, named after its role and the circuit index of the component that
    holds it.
    """
    if role is WellRole.PRODUCTION:
        return PRODUCTION_ASSET_GROUP
    return f"{role}:{component_idx}"


class WellComponent(FlowComponent):
    """Abstract base for all wellbore components (injection and production).

    Concrete implementations: LumpedInjectionWell, NumericalInjectionWell,
    LumpedProductionWell, NumericalProductionWell, LumpedProductionWellWithPump.

    All wellbore geometry fields live here — subclasses add fluid/physics fields.
    """

    prev: int = Field(frozen=True)
    """Circuit index of the upstream component."""
    next: int = Field(frozen=True)
    """Circuit index of the downstream component."""
    well_length: PositiveFloat = Field(frozen=True)
    """Total wellbore length from wellhead to bottom (m)."""
    diameter: PositiveFloat = Field(frozen=True)
    """Wellbore inner diameter (m)."""
    pipe_roughness: PositiveFloat = Field(frozen=True)
    """Absolute pipe wall roughness for Darcy-Weisbach friction (m)."""
    gravity: PositiveFloat = Field(default=GRAVITY, frozen=True)
    """Gravitational acceleration (m/s²) — defaults to core/constants.py's
    GRAVITY, overridable per well since gravity varies regionally."""

    @abstractmethod
    def solve(self, inlet: Stream, step: TimeStep) -> Stream:
        """Compute and return the outlet fluid state from the inlet state through the wellbore."""

    def drilling_quantities(self) -> list[DrillingQuantity]:
        """Report this well as one drilled section.

        The well at the circuit entry (``component_idx == 0``) is the
        injection well. Any other well is horizontal if its
        ``angle_from_vert_deg`` (``NumericalWell`` only) is 90, and a
        vertical production section otherwise.
        """
        if self.component_idx == 0:
            role = WellRole.INJECTION
        elif getattr(self, "angle_from_vert_deg", None) == HORIZONTAL_ANGLE_DEG:
            role = WellRole.HORIZONTAL
        else:
            role = WellRole.PRODUCTION
        return [
            DrillingQuantity(
                role=role,
                length_m=self.well_length,
                diameter_m=self.diameter,
                asset_group=default_asset_group(role, self.component_idx),
            ),
        ]

    def cost_items(self, basis: SizingBasis, context: CostContext) -> list[CostItem]:
        """Report no equipment beyond the drilling, which ``drilling_quantities`` reports.

        A well that carries equipment, such as a downhole pump, overrides this.

        Args:
            basis: Unused.
            context: Unused.

        Returns:
            An empty list.
        """
        return []

    def _sizing_quantities(self) -> dict[str, float]:
        """The step's friction loss (``state.delta_p_friction``), for the startup pump.

        A well's drilling is priced from its geometry, so nothing else is
        sized on its run. A pumped well adds its pump's power.
        """
        return {FRICTION_LOSS_QUANTITY: self.state.delta_p_friction.get_fresh()}

    def startup_friction_loss_Pa(self) -> float:
        """The well's wall friction on its first step (Pa): its share of what starts a thermosiphon's flow."""
        return self.sizing.first(FRICTION_LOSS_QUANTITY)

    def _downhole_pump_item(self, basis: SizingBasis) -> CostItem:
        """The downhole pump's electricity draw, sized on ``basis`` over this well's steps.

        Read from ``sizing``'s ``pump_power_watts``, which a pumped well's
        ``_sizing_quantities`` reports, or for ``SizingBasis.LAST_STEP``
        from ``state``. Its capital cost is not modeled, so the item
        carries the parasitic power only.

        Args:
            basis: Which part of the run sizes the pump.

        Returns:
            One item, named ``downhole_pump``.
        """
        match basis:
            case SizingBasis.AVERAGE:
                power_w = self.sizing.mean("pump_power_watts")
            case SizingBasis.PEAK:
                power_w = self.sizing.peak("pump_power_watts")
            case SizingBasis.LAST_STEP:
                power_w = self.state.pump_power_watts.get_fresh()
        return CostItem(
            name="downhole_pump",
            category=CostCategory.DRILLING,
            capex_usd=0.0,
            parasitic_power_W=power_w,
        )
