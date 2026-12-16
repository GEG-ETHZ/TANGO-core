# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Abstract base for surface / power-plant components in tango."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass

from pydantic import Field, PositiveFloat

from tango_core.core.component import FlowComponent
from tango_core.core.costs import SizingBasis
from tango_core.core.specs import Common
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import TimeStep


@dataclass(frozen=True)
class NetOutput:
    """A surface's net electric and thermal power for one sizing basis."""

    electric_W: float  # noqa: N815
    """Net electric power (W): generation less the loads the plant's own solve models
    (for a TESPy plant, every ``role: net_electric`` node). Loads reported as cost
    items, such as cooling fans and downhole pumps, are not subtracted here."""
    thermal_W: float  # noqa: N815
    """Net thermal power delivered (W)."""


class SurfaceComponent(FlowComponent):
    """Abstract base for surface / power-plant components.

    The surface component is always at component_idx=0 (the BC checkpoint).
    Its injection_pressure field provides the initial guess to SystemBCIteration.
    Concrete implementation: GraphSurface, which builds its TESPy network
    from a YAML power_plant.nodes/edges block rather than hardcoding a fixed
    topology — see components/surface/graph.py for the single-flash,
    direct-heat, or any other plant design.
    """

    prev: int = Field(frozen=True)
    """Circuit index of the upstream component."""
    next: int = Field(frozen=True)
    """Circuit index of the downstream component."""
    common: Common = Field(frozen=True)
    """Shared fluid/rock parameters — a reference to the SAME Common
    instance every other component in the Workflow holds, not an
    independent copy. Provides surface_temperature/surface_pressure
    (ambient BC state). See core/specs.py."""
    injection_pressure: PositiveFloat
    """Injection wellhead pressure (Pa): the pressure the plant delivers at its outlet.

    Fixed for the whole run, except when a ``grouped_subsurface`` is the
    circuit entry: that loop solves for the injection pressure it needs, and
    ``SystemBCIteration`` sets it here every pass (``set_injection_pressure``),
    so the configured value is only the first timestep's starting guess and
    ``.results.yml`` holds the last timestep's solved value. Not frozen,
    unlike the other fields here, for that reason, and because tests and
    tools set it directly on a built component (see Component's class
    docstring).
    """
    pipe_diameter: PositiveFloat = Field(frozen=True)
    """Surface pipe inner diameter (m)."""
    pipe_roughness: PositiveFloat = Field(frozen=True)
    """Absolute pipe wall roughness (m)."""
    approach_temperature: PositiveFloat = Field(frozen=True)
    """Heat exchanger approach temperature (K).

    Residual gap between the cooled fluid's final temperature and the ambient
    temperature into which heat is being rejected.
    """
    target_extraction_pressure: PositiveFloat = Field(frozen=True)
    """Minimum required extraction pressure at the surface inlet (Pa).
    Sourced from ``sim_config.target_extraction_pressure`` — the SINGLE
    shared source, threaded in by ``_build_components`` (see that field's
    docstring in ``core/specs.py``). Any pump-bearing production well in
    the same Workflow declares a field of this exact same name and
    receives the identical value the same way — do not set this directly
    in a component's own YAML block (``_build_components`` now rejects
    that explicitly)."""

    def set_injection_pressure(self, P: float) -> None:
        """Set the injection wellhead pressure (Pa) the plant delivers on its next solve."""
        self.injection_pressure = P

    def get_injection_pressure(self) -> float:
        """Return the injection wellhead pressure (Pa) the plant delivers."""
        return self.injection_pressure

    @abstractmethod
    def solve(self, inlet: Stream, step: TimeStep) -> Stream:
        """Compute power plant outputs, and compute and return the reinjection state from the production inlet."""

    @abstractmethod
    def net_output(self, basis: SizingBasis) -> NetOutput:
        """Return the plant's net electric and thermal power over the run, sized by ``basis``.

        The economic component reads a surface's output only through this
        method, so any surface (a TESPy network, an external plant model)
        can be costed.
        """
