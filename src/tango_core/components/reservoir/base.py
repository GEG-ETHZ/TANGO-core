# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Abstract base for reservoir components in tango."""

from __future__ import annotations

from abc import abstractmethod

from pydantic import Field, PositiveFloat

from tango_core.config.specs import ReservoirSpec
from tango_core.core.component import FlowComponent
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import TimeStep


class ReservoirComponent(FlowComponent, ReservoirSpec):
    """Abstract base for all reservoir components.

    Implemented by ``LumpedReservoir`` and ``GringartenReservoir``. External
    simulators (CMG, MOOSE) are meant to implement this interface as
    adapters; none exists yet. The config fields come from ``ReservoirSpec``
    (``tango_core.config.specs``). The native implementations assume
    incompressible steady flow, through porous rock (``LumpedReservoir``) or
    through fractures (``GringartenReservoir``); external simulators may
    relax this assumption during transients.
    """

    prev: int = Field(frozen=True)
    """Circuit index of the upstream component."""
    next: int = Field(frozen=True)
    """Circuit index of the downstream component."""
    # Redeclared from ReservoirSpec, where it is optional because a circuit
    # derives it: the fracking-safety ceiling of a run needs it.
    hydro_static_pressure: PositiveFloat = Field(frozen=True)  # ty: ignore[incompatible-mutable-override]
    """Hydrostatic pressure at reservoir depth (Pa), used only for the
    fracking-safety ceiling. Derived from the config as ``brine_density ×
    gravity × reservoir_depth`` (see ``tango_core.config.linked_quantities``),
    so it's the same pressure the reservoir starts at; a config value that
    disagrees raises ``ConfigError``. For another in-situ density, set
    ``brine_density`` and leave this out."""

    @property
    def allowed_over_pressure(self) -> float:
        """Pressure the injection may add above hydrostatic before the rock fractures (Pa)."""
        return self.over_pressure_percentage / 100.0 * self.hydro_static_pressure

    @abstractmethod
    def solve(self, inlet: Stream, step: TimeStep) -> Stream:
        """Compute and return the reservoir outlet state from the injection inlet state."""

    @abstractmethod
    def fracking_flow_threshold(self, wellbore_diameter: float, mu: float, rho: float) -> float:
        """Largest mass rate the reservoir takes before its pressure drop exceeds ``allowed_over_pressure`` (kg/s).

        The flow-induced half of the fracking limit, checked by
        ``SystemBCIteration``. Each reservoir answers from its own flow model.

        Args:
            wellbore_diameter: Injection well diameter (m).
            mu: Fluid dynamic viscosity at the injection well outlet (Pa·s).
            rho: Fluid density at the injection well outlet (kg/m³).
        """
