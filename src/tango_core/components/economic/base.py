# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Abstract base for economic components in tango."""

from __future__ import annotations

from abc import abstractmethod
from typing import TYPE_CHECKING

from pydantic import Field

from tango_core.core.component import Component
from tango_core.core.policies import MainProduct, ProjectMaturity

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tango_core.core.component import FlowComponent


class EconomicComponent(Component):
    """Abstract base for economic components.

    Economic components run exactly once, after all physical timesteps are
    complete, and compute project-level metrics (CAPEX, LCOE, etc.) from the
    other components' final solved state — not once per timestep like every
    other component. It is a plain ``Component``, not a ``FlowComponent``:
    no fluid flows through it, so it has no ``inlet``/``outlet`` and its
    ``solve()`` takes no inlet. See ``SystemDirect.finalize()`` and
    ``Workflow._build_economic_component()`` for how this is wired: an
    economic component is deliberately excluded from the per-timestep
    ``_ordered``/``_by_idx`` circuit (no ``prev``/``next``). Instead the
    orchestrator passes every other component and the project lifetime to
    ``solve()`` — see ``DoubletEconomicComponent`` for the concrete
    implementation.
    """

    project_maturity: ProjectMaturity = Field(frozen=True)
    """Whether wells/permitting/exploration already exist (BROWN_FIELD) or
    must still be paid for (GREEN_FIELD)."""
    discount_rate: float = Field(frozen=True)
    """Discount rate as a dimensionless fraction (e.g. 0.095 = 9.5%)."""
    main_product: MainProduct = Field(default=MainProduct.ELECTRICITY, frozen=True)
    """Which output is the plant's primary product — determines LCOE vs LCOH."""

    @abstractmethod
    def solve(self, components: Mapping[str, FlowComponent], lifetime: float) -> None:
        """Compute economic metrics from the other components' final solved state.

        Args:
            components: Every flow component in the run, keyed by YAML name.
            lifetime: Project lifetime (s), where the run's time grid ends.
        """
        ...
