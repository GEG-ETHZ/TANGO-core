# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""An AGS subsurface grouped into one component: injection well -> horizontal well -> production well.

An advanced geothermal system (AGS) circulates its working fluid through a
sealed loop: down a vertical injection well, along a horizontal well at
depth, and back up a vertical production well, exchanging heat with the
rock by conduction only. ``GroupedSubsurfaceComponent`` groups those three
wells into one circuit component, so the whole subsurface can be simulated
by different models behind the same config shape:

- ``NumericalGroupedSubsurface`` (variant ``numerical``): the three wells are
  ``NumericalWell`` segments marched in sequence, exactly as when they are
  configured as three separate components.
- ``ExternalLoopSubsurface`` (variant ``external``): a subsurface-loop module
  (RAFT, for one) simulates the wells and the surrounding rock. Its segment
  blocks give only geometry (``well_length``, ``diameter``,
  ``pipe_roughness``); ``module`` names the module by the name its package
  registers, and ``template`` the file in the module's template folder that
  the module reads. How the module runs (in TANGO's process, or on a server)
  is not the scenario's: the modules file says it (see
  ``tango_core.external.modules_file``, ``tango_core.external.loop_connection``
  and ``tango_core.external.loop_wrapper``)::

      grouped_subsurface:
        type: grouped_subsurface
        variant: external
        module: raft
        template: config_example_AGS_coupled_single.yaml

The loop's geometry is given as three segment blocks, each a well config::

    grouped_subsurface:
      type: grouped_subsurface
      variant: numerical
      component_idx: 0
      prev: 1
      next: 1
      injection_well: {well_length: 8000.0, diameter: 0.311, pipe_roughness: 5.5e-5}
      horizontal_well: {well_length: 3000.0, diameter: 0.311, pipe_roughness: 5.5e-5}
      production_well: {diameter: 0.311, pipe_roughness: 5.5e-5}

The production well's length and the horizontal well's ``wellhead_depth``
both equal the injection well's length, and ``layout.well_spacing`` equals
the horizontal well's length; these are derived (see
``tango_core.config.linked_quantities``). The loop sets each segment's
``common``, circuit indices, ``save_interval`` and
``angle_from_vert_deg`` itself, so a segment block may not give them.

Mass flow rate is assumed constant around the loop: the outlet carries the
inlet's mass rate.

Boundary conditions
-------------------
The loop is solved with its mass flow and temperature fixed at the inlet
(injection wellhead) and its pressure fixed at the outlet (production
wellhead), and it solves for the injection pressure that delivers that:

- **Inlet, set by tango:** the mass rate (``sim_config.mass_rate``) and the
  injection enthalpy (the surface plant's outlet, converged by
  ``SystemBCIteration``).
- **Outlet, set by tango:** the production wellhead pressure,
  ``target_extraction_pressure`` (from ``sim_config``, the same value the
  surface plant gets as the minimum pressure it needs at its inlet).
- **Solved by the subsurface model:** the injection wellhead pressure
  (``state.P_inlet``), the production temperature and enthalpy, and, for
  an external module, the production mass flow.

``SystemBCIteration`` hands the solved injection pressure to the surface
plant in the same pass (``SurfaceComponent.set_injection_pressure``), so the
plant's circulation pump or valve delivers exactly the pressure the loop
needs. The surface plant's configured ``injection_pressure`` is then only
the first timestep's starting guess.

Why this way round: an external simulator (RAFT) may later lose fluid to
storage or leak-off. With the injected mass rate set at the inlet, a loss
shows up as a lower production flow, where a makeup tank can replace it
(GitHub #63); with the pressure set at the inlet instead, a loss would
change the injected rate, which tango controls. RAFT's own template is set
up this way too. Both variants use these boundary conditions, so they stay
directly comparable.

The numerical variant marches its wells from the inlet, so it finds the
injection pressure by shooting (``NumericalGroupedSubsurface``'s
``solve_for_outlet_pressure``): it marches from a trial injection pressure
and corrects the trial until the production pressure matches the target.
Given the injection pressure the old inlet-pressure-driven march used, it
reproduces that march's results (tested to 1e-6 relative in
``tests/unit/test_grouped_subsurface.py``).
"""

from __future__ import annotations

import copy
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from tango_core.components.well.base import HORIZONTAL_ANGLE_DEG, WellRole, default_asset_group
from tango_core.components.well.numerical import (
    NumericalInjectionWell,
    NumericalProductionWell,
    NumericalWell,
)
from tango_core.core.component import FlowComponent
from tango_core.core.costs import FRICTION_LOSS_QUANTITY, DrillingQuantity
from tango_core.core.errors import ConfigError, ConvergenceError
from tango_core.core.fluid_state import FluidState
from tango_core.core.fluid_utils import mean_velocity, pressure_drop_friction, reynolds_number
from tango_core.core.locked_state import LockedState
from tango_core.core.physics_models import FrictionModel, compute_friction_factor
from tango_core.core.specs import Common
from tango_core.core.state_methods import StateMethods
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import TimeStep
from tango_core.external.loop_connection import loop_backend
from tango_core.external.loop_wrapper import ExternalLoopWrapper
from tango_module_sdk.contract.envelope import TemplateName
from tango_module_sdk.contract.subsurface_loop import LoopGeometry, LoopSetup

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tango_core.core.costs import CostContext, CostItem, SizingBasis

SEGMENT_NAMES: tuple[str, str, str] = ("injection_well", "horizontal_well", "production_well")
"""The loop's segment blocks, in flow order."""

_SEGMENT_ANGLE_FROM_VERT_DEG: dict[str, float] = {
    "injection_well": 0.0,
    "horizontal_well": HORIZONTAL_ANGLE_DEG,
    "production_well": 180.0,
}

LOOP_SET_SEGMENT_KEYS: tuple[str, ...] = (
    "common",
    "component_idx",
    "prev",
    "next",
    "save_interval",
    "angle_from_vert_deg",
)
"""Segment fields the loop sets from its own fields; a segment block may not give them."""

_SHOOTING_REL_TOL: float = 1e-9
"""Relative tolerance on the production wellhead pressure for the numerical variant's shooting
solve (about 0.007 Pa at 7 MPa): tight enough that the solve reproduces an inlet-pressure-driven
march to far better than 1e-6."""

_SHOOTING_MAX_ITER: int = 20
"""Maximum marches the numerical variant's shooting solve tries before raising ``ConvergenceError``.
For liquid water the production pressure moves almost one-for-one with the injection pressure, so
it usually converges in 2-4."""


def _ls_nan() -> LockedState[float]:
    ls: LockedState[float] = LockedState(float("nan"))
    ls.mark_stale()
    return ls


@dataclass(frozen=True)
class GroupedSubsurfaceState(StateMethods):
    """Loop inlet (injection wellhead) and outlet (production wellhead) state for one solve."""

    h_inlet: LockedState[float] = field(default_factory=_ls_nan)
    """Specific enthalpy (J/kg) entering the injection well."""
    T_inlet: LockedState[float] = field(default_factory=_ls_nan)
    """Temperature (K) entering the injection well."""
    P_inlet: LockedState[float] = field(default_factory=_ls_nan)
    """Pressure (Pa) at the injection wellhead, solved by the subsurface model so the production wellhead
    reaches ``target_extraction_pressure``; ``SystemBCIteration`` makes it the surface plant's injection
    pressure."""
    mass_rate: LockedState[float] = field(default_factory=_ls_nan)
    """Mass flow rate (kg/s) around the loop."""
    h_outlet: LockedState[float] = field(default_factory=_ls_nan)
    """Specific enthalpy (J/kg) leaving the production well."""
    T_outlet: LockedState[float] = field(default_factory=_ls_nan)
    """Temperature (K) at the production wellhead."""
    P_outlet: LockedState[float] = field(default_factory=_ls_nan)
    """Pressure (Pa) at the production wellhead: ``target_extraction_pressure``, which tango sets (to
    within the numerical variant's shooting tolerance)."""
    heat_extracted_watts: LockedState[float] = field(default_factory=_ls_nan)
    """Rate of energy the fluid gains around the loop (W): ``mass_rate * (h_outlet - h_inlet)``."""
    delta_p_friction: LockedState[float] = field(default_factory=_ls_nan)
    """Frictional pressure loss around the loop, a positive magnitude (Pa): the wall friction of all
    three segments."""


@dataclass
class GroupedSubsurfaceHistory:
    """Per-timestep history of ``GroupedSubsurfaceState``, one list per field."""

    h_inlet: list[float] = field(default_factory=list)
    T_inlet: list[float] = field(default_factory=list)
    P_inlet: list[float] = field(default_factory=list)
    mass_rate: list[float] = field(default_factory=list)
    h_outlet: list[float] = field(default_factory=list)
    T_outlet: list[float] = field(default_factory=list)
    P_outlet: list[float] = field(default_factory=list)
    heat_extracted_watts: list[float] = field(default_factory=list)
    delta_p_friction: list[float] = field(default_factory=list)

    def record(self, state: GroupedSubsurfaceState) -> None:
        """Append ``state`` as one timestep entry."""
        self.h_inlet.append(state.h_inlet.get_fresh())
        self.T_inlet.append(state.T_inlet.get_fresh())
        self.P_inlet.append(state.P_inlet.get_fresh())
        self.mass_rate.append(state.mass_rate.get_fresh())
        self.h_outlet.append(state.h_outlet.get_fresh())
        self.T_outlet.append(state.T_outlet.get_fresh())
        self.P_outlet.append(state.P_outlet.get_fresh())
        self.heat_extracted_watts.append(state.heat_extracted_watts.get_fresh())
        self.delta_p_friction.append(state.delta_p_friction.get_fresh())


def profile_friction_loss_Pa(
    s_nodes: Sequence[float],
    P_nodes: Sequence[float],
    h_nodes: Sequence[float],
    mass_rate_elements: Sequence[float],
    *,
    diameter: float,
    roughness: float,
    friction_model: FrictionModel,
    common: Common,
) -> float:
    """Wall friction (Pa) along a well profile an external simulator reports, by tango's own friction model.

    Each element between two nodes loses Darcy-Weisbach friction over its
    length, with the fluid's density and viscosity averaged over its two
    nodes and the friction factor from ``friction_model``: the same
    calculation a numerical well makes per cell. This uses only the
    profile's reported state, not how the simulator got it.

    Args:
        s_nodes: Distance (m) of each node along the well, in flow order.
        P_nodes: Pressure (Pa) at each node.
        h_nodes: Specific enthalpy (J/kg) at each node.
        mass_rate_elements: Mass flow (kg/s) through each element; one fewer than the nodes.
        diameter: Inner diameter (m).
        roughness: Absolute wall roughness (m).
        friction_model: Friction factor correlation.
        common: Fluid name and property backend.

    Returns:
        The summed friction, a positive magnitude (Pa).

    Raises:
        ValueError: The profile's lengths don't match: ``s_nodes``,
            ``P_nodes``, and ``h_nodes`` need one entry per node, and
            ``mass_rate_elements`` one per element between them.
    """
    n_nodes = len(s_nodes)
    if len(P_nodes) != n_nodes or len(h_nodes) != n_nodes or len(mass_rate_elements) != n_nodes - 1:
        raise ValueError(
            f"A well profile needs one pressure and enthalpy per node and one mass rate per element; got "
            f"{n_nodes} nodes, {len(P_nodes)} pressures, {len(h_nodes)} enthalpies, and "
            f"{len(mass_rate_elements)} mass rates.",
        )
    states = [
        FluidState.with_HP(common.fluid_name, h, P, common.coolprop_backend)
        for h, P in zip(h_nodes, P_nodes, strict=True)
    ]
    total = 0.0
    for i, mass_rate in enumerate(mass_rate_elements):
        flow = abs(mass_rate)
        if flow == 0.0:
            continue
        rho = 0.5 * (states[i].rho + states[i + 1].rho)
        mu = 0.5 * (states[i].mu + states[i + 1].mu)
        friction_factor = compute_friction_factor(
            friction_model,
            reynolds_number(flow, diameter, mu),
            diameter,
            roughness,
        )
        length = abs(s_nodes[i + 1] - s_nodes[i])
        total += pressure_drop_friction(
            friction_factor,
            length,
            diameter,
            rho,
            mean_velocity(flow, rho, diameter),
        )
    return total


class SegmentGeometry(Protocol):
    """What the loop needs to know of a segment to report it as a drilled section."""

    @property
    def well_length(self) -> float:
        """Drilled length (m)."""
        ...

    @property
    def diameter(self) -> float:
        """Inner diameter (m)."""
        ...


class GroupedSubsurfaceComponent(FlowComponent, ABC):
    """Abstract base for a component covering a whole closed (AGS) loop. See the module docstring."""

    prev: int = Field(frozen=True)
    """Circuit index of the upstream component (the surface)."""
    next: int = Field(frozen=True)
    """Circuit index of the downstream component (the surface)."""
    common: Common = Field(frozen=True)
    """Shared fluid/rock parameters: the same ``Common`` instance every other
    component in the Workflow holds."""
    target_extraction_pressure: PositiveFloat = Field(frozen=True)
    """Production wellhead pressure (Pa) the loop delivers: its outlet boundary condition (see the
    module docstring). From ``sim_config.target_extraction_pressure``, the same value the surface plant
    gets as the minimum pressure it needs at its inlet."""

    state: GroupedSubsurfaceState = Field(default_factory=GroupedSubsurfaceState)
    history: GroupedSubsurfaceHistory = Field(default_factory=GroupedSubsurfaceHistory)

    @abstractmethod
    def segments(self) -> tuple[SegmentGeometry, SegmentGeometry, SegmentGeometry]:
        """Return the injection, horizontal and production segments, in flow order."""

    def drilling_quantities(self) -> list[DrillingQuantity]:
        """Report the three segments as injection, horizontal and production sections."""
        roles = (WellRole.INJECTION, WellRole.HORIZONTAL, WellRole.PRODUCTION)
        return [
            DrillingQuantity(
                role=role,
                length_m=segment.well_length,
                diameter_m=segment.diameter,
                asset_group=default_asset_group(role, self.component_idx),
            )
            for role, segment in zip(roles, self.segments(), strict=True)
        ]

    def _sizing_quantities(self) -> dict[str, float]:
        """The step's friction loss (``state.delta_p_friction``), for the startup pump.

        The loop's drilling is priced from its geometry, and it carries no
        pump, so nothing else is sized on its run.
        """
        return {FRICTION_LOSS_QUANTITY: self.state.delta_p_friction.get_fresh()}

    def startup_friction_loss_Pa(self) -> float:
        """The loop's wall friction on its first step (Pa): its share of what starts a thermosiphon's flow."""
        return self.sizing.first(FRICTION_LOSS_QUANTITY)

    def cost_items(self, basis: SizingBasis, context: CostContext) -> list[CostItem]:
        """Report no equipment beyond the drilling: the loop's segments carry no downhole pump.

        Args:
            basis: Unused.
            context: Unused.

        Returns:
            An empty list.
        """
        return []

    @abstractmethod
    def solve_for_outlet_pressure(self, inlet: Stream, P_outlet: float, step: TimeStep) -> Stream:
        """Solve the loop for its injection pressure, given the inlet's mass rate and enthalpy and the production pressure.

        ``inlet.P`` is only a starting guess for the injection pressure; the
        solved value is ``state.P_inlet``. See the module docstring.

        Args:
            inlet: The stream entering the injection well.
            P_outlet: The production wellhead pressure (Pa) to deliver.
            step: The step being solved over.

        Returns:
            The stream leaving the production well, at ``P_outlet``.
        """

    def solve(self, inlet: Stream, step: TimeStep) -> Stream:
        """Solve the loop with its production wellhead at ``target_extraction_pressure`` (see the module docstring)."""
        return self.solve_for_outlet_pressure(inlet, self.target_extraction_pressure, step)

    def required_injection_pressure(self) -> float:
        """Return the injection wellhead pressure (Pa) the last solve found, for ``SystemBCIteration``."""
        return self.state.P_inlet.get_fresh()

    def _record_loop_state(
        self,
        inlet: Stream,
        P_inlet: float,
        h_outlet: float,
        P_outlet: float,
        T_inlet: float,
        T_outlet: float,
    ) -> Stream:
        """Write ``state`` and ``outlet`` from the loop's inlet and outlet conditions, and return ``outlet``.

        ``P_inlet`` is the solved injection pressure, not ``inlet.P`` (a
        starting guess). The outlet's mass rate is the inlet's (constant mass
        flow around the loop). ``state.delta_p_friction`` is left to the
        variant, which knows its loop's friction at a different point.
        """
        s = self.state
        h_inlet = inlet.h.get_fresh()
        mass_rate = inlet.mass_rate.get_fresh()
        s.h_inlet.update(h_inlet)
        s.T_inlet.update(T_inlet)
        s.P_inlet.update(P_inlet)
        s.mass_rate.update(mass_rate)
        s.h_outlet.update(h_outlet)
        s.T_outlet.update(T_outlet)
        s.P_outlet.update(P_outlet)
        s.heat_extracted_watts.update(mass_rate * (h_outlet - h_inlet))
        self.outlet.h.update(h_outlet)
        self.outlet.P.update(P_outlet)
        self.outlet.mass_rate.update(mass_rate)
        return self.outlet


class NumericalGroupedSubsurface(GroupedSubsurfaceComponent):
    """Closed loop simulated by three ``NumericalWell`` segments marched in sequence.

    Gives the same result as configuring the three wells as separate
    circuit components; see the module docstring for the config shape.
    """

    injection_well: NumericalInjectionWell
    """The injection segment: a numerical injection well's config block."""
    horizontal_well: NumericalWell
    """The horizontal segment: a numerical horizontal well's config block."""
    production_well: NumericalProductionWell
    """The production segment: a numerical production well's config block."""

    @model_validator(mode="before")
    @classmethod
    def _configure_segments(cls, data: Any) -> Any:
        """Give each segment block the fields the loop sets for it (see ``LOOP_SET_SEGMENT_KEYS``).

        Raises:
            ConfigError: A segment block gives one of those fields itself.
        """
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for name in SEGMENT_NAMES:
            segment = data.get(name)
            if not isinstance(segment, dict):
                continue
            given = sorted(set(LOOP_SET_SEGMENT_KEYS) & segment.keys())
            if given:
                raise ConfigError(
                    f"grouped_subsurface.{name} gives {given!r}, which the loop sets for each segment itself; "
                    "leave them out of the segment block.",
                )
            data[name] = {
                **segment,
                "common": data.get("common"),
                "component_idx": data.get("component_idx"),
                "prev": data.get("component_idx"),
                "next": data.get("component_idx"),
                "save_interval": data.get("save_interval", 1),
                "angle_from_vert_deg": _SEGMENT_ANGLE_FROM_VERT_DEG[name],
            }
        return data

    @model_serializer(mode="wrap")
    def _omit_loop_set_segment_keys(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Leave the loop-set fields out of each serialized segment block, so the dump loads back."""
        data: dict[str, Any] = handler(self)
        for name in SEGMENT_NAMES:
            segment = data.get(name)
            if isinstance(segment, dict):
                for key in LOOP_SET_SEGMENT_KEYS:
                    segment.pop(key, None)
        return data

    def segments(self) -> tuple[NumericalWell, NumericalWell, NumericalWell]:
        """Return the three segments in flow order."""
        return self.injection_well, self.horizontal_well, self.production_well

    def init(self) -> None:
        """Compute each segment's derived quantities."""
        for segment in self.segments():
            segment.init()

    def _march(self, inlet: Stream, P_inlet: float, step: TimeStep) -> Stream:
        """March the injection, horizontal and production wells in sequence from injection pressure ``P_inlet``."""
        stream = Stream.fresh(h=inlet.h.get_fresh(), P=P_inlet, mass_rate=inlet.mass_rate.get_fresh())
        for segment in self.segments():
            stream = segment.solve(stream, step)
        return stream

    def solve_for_outlet_pressure(self, inlet: Stream, P_outlet: float, step: TimeStep) -> Stream:
        """Find the injection pressure whose march delivers ``P_outlet`` at the production wellhead (shooting).

        Each trial restores the segments to the state they had when this
        solve started and marches all three wells from a trial injection
        pressure, so a trial never builds on another. The first trial starts
        from ``inlet.P``. The second assumes the production pressure moves
        one-for-one with the injection pressure (nearly true for liquid
        water); later trials use the secant through the last two. A trial
        whose production pressure is within ``_SHOOTING_REL_TOL`` of
        ``P_outlet`` is kept, its segments' state included, so the result is
        exactly an ordinary march from the found injection pressure.

        Raises:
            ConvergenceError: No trial reaches ``P_outlet`` within
                ``_SHOOTING_MAX_ITER`` marches.
        """
        start = {
            name: segment.snapshot_convergence_state()
            for name, segment in zip(SEGMENT_NAMES, self.segments(), strict=True)
        }
        P_in = inlet.P.get_fresh()
        previous: tuple[float, float] | None = None  # (injection pressure, residual) of the last trial
        for _ in range(_SHOOTING_MAX_ITER):
            for name, segment in zip(SEGMENT_NAMES, self.segments(), strict=True):
                segment.restore_convergence_state(start[name])
                segment.mark_all_stale()
            outlet = self._march(inlet, P_in, step)
            residual = outlet.P.get_fresh() - P_outlet
            if abs(residual) <= _SHOOTING_REL_TOL * abs(P_outlet):
                self.state.delta_p_friction.update(
                    sum(
                        (segment.state.delta_p_friction.get_fresh() for segment in self.segments()),
                        start=0.0,
                    ),
                )
                return self._record_loop_state(
                    inlet,
                    P_inlet=P_in,
                    h_outlet=outlet.h.get_fresh(),
                    P_outlet=outlet.P.get_fresh(),
                    T_inlet=self.injection_well.state.T_inlet.get_fresh(),
                    T_outlet=self.production_well.state.T_outlet.get_fresh(),
                )
            if previous is None or previous[1] == residual:
                pressure_step = -residual
            else:
                slope = (residual - previous[1]) / (P_in - previous[0])
                pressure_step = -residual / slope
            previous = (P_in, residual)
            P_in += pressure_step
        raise ConvergenceError(
            f"grouped_subsurface (numerical): no injection pressure found that delivers the production "
            f"wellhead pressure {P_outlet:.6g} Pa within {_SHOOTING_MAX_ITER} marches (last trial "
            f"{P_in:.6g} Pa).",
        )

    def snapshot_convergence_state(self) -> Any:
        """Deep-copy the loop's own ``state`` and every segment's (see ``Component.snapshot_convergence_state``)."""
        return {
            "loop": copy.deepcopy(self.state),
            **{
                name: segment.snapshot_convergence_state()
                for name, segment in zip(SEGMENT_NAMES, self.segments(), strict=True)
            },
        }

    def restore_convergence_state(self, snapshot: Any) -> None:
        """Restore the loop's own ``state`` and every segment's from a ``snapshot_convergence_state()`` result."""
        self.state = copy.deepcopy(snapshot["loop"])
        for name, segment in zip(SEGMENT_NAMES, self.segments(), strict=True):
            segment.restore_convergence_state(snapshot[name])

    def accept_timestep(self) -> None:
        """Pass the accept on to every segment."""
        for segment in self.segments():
            segment.accept_timestep()

    def _state_history_pairs(self) -> list[tuple[Any, Any]]:
        """Add every segment's ``(state, history)`` pairs to the loop's own."""
        pairs = super()._state_history_pairs()
        for segment in self.segments():
            pairs.extend(segment._state_history_pairs())
        return pairs


class WellSegment(BaseModel):
    """One segment of a grouped subsurface whose wells an external simulator models: geometry only."""

    model_config = ConfigDict(extra="forbid")

    well_length: PositiveFloat = Field(frozen=True)
    """Segment length along the flow path (m)."""
    diameter: PositiveFloat = Field(frozen=True)
    """Inner diameter (m)."""
    pipe_roughness: PositiveFloat = Field(frozen=True)
    """Absolute wall roughness (m)."""
    wellhead_depth: float = Field(default=0.0, frozen=True)
    """True vertical depth (m) of the segment's shallow end; for the horizontal
    well, derived from the injection well's length (see
    ``tango_core.config.linked_quantities``)."""


class ExternalLoopSubsurface(GroupedSubsurfaceComponent):
    """Closed loop simulated by a subsurface-loop module: wells and surrounding rock (variant ``external``).

    The module is named by the name its package registers (``module``) and reached in TANGO's
    process or over REST, as the run's modules file says (``tango_core.external.modules_file``),
    through the loop's wrapper (``loop_model``, see ``tango_core.external.loop_wrapper``), which
    holds the model's per-timestep ``state`` and ``history``. The loop's contract describes it as one well with one diameter and roughness, so
    the three segments must share them; the segments give only geometry.
    """

    keeps_external_state: ClassVar[bool] = True
    """The model holds its own rock and fluid state, committed only by ``accept()``."""

    injection_well: WellSegment
    """The injection segment's geometry."""
    horizontal_well: WellSegment
    """The horizontal segment's geometry."""
    production_well: WellSegment
    """The production segment's geometry."""
    module: str = Field(min_length=1, frozen=True)
    """The module, by the name its package registers under the ``tango.modules`` entry-point group
    (``raft`` for the RAFT module). It also names the model's records: ``<component>.<module>_<value>``."""
    template: TemplateName = Field(frozen=True)
    """The module's template: a file in the module's template folder, named relative to it
    (``config_example_AGS_coupled_single.yaml`` for the RAFT example). The modules file gives
    the folder, or the module's server was started on it."""
    loop_model: ExternalLoopWrapper = Field(default_factory=ExternalLoopWrapper)
    """The wrapper that reaches the module, with the model's own per-timestep ``state`` and ``history``."""
    friction_model: FrictionModel = Field(default=FrictionModel.HAALAND, frozen=True)
    """Friction factor correlation tango uses to work out the loop's wall friction from the well profile
    the module reports (see ``accept_timestep``). The contract carries no friction of its own; for the
    RAFT module, tango's default, Haaland, comes out 0 to 2% below the Churchill (1977) factor RAFT uses."""

    def segments(self) -> tuple[WellSegment, WellSegment, WellSegment]:
        """Return the three segments in flow order."""
        return self.injection_well, self.horizontal_well, self.production_well

    def init(self) -> None:
        """Check the segments, connect to the module, and have it check its settings against this config.

        Raises:
            ConfigError: The segments differ in diameter or roughness, the modules file does
                not say how the module runs, the module cannot be reached, or its settings disagree with this config (see
                ``ExternalLoopWrapper.prepare``).
        """
        for quantity in ("diameter", "pipe_roughness"):
            values = {getattr(segment, quantity) for segment in self.segments()}
            if len(values) > 1:
                raise ConfigError(
                    f"grouped_subsurface: {self.module} models the loop as one well, so all "
                    f"three segments need the same {quantity}; got {sorted(values)}.",
                )
        backend, url = loop_backend(self.module)
        self.loop_model.connect(self.module, backend, url)
        geometry = LoopGeometry(
            injection_length=self.injection_well.well_length,
            horizontal_length=self.horizontal_well.well_length,
            production_length=self.production_well.well_length,
            diameter=self.injection_well.diameter,
            pipe_roughness=self.injection_well.pipe_roughness,
        )
        self.loop_model.prepare(self.common, LoopSetup(template=self.template, geometry=geometry))

    def solve_for_outlet_pressure(self, inlet: Stream, P_outlet: float, step: TimeStep) -> Stream:
        """Run one trial of the loop model over this timestep, with the model solving for the injection pressure.

        The loop's friction is left to ``accept_timestep``, since the model's well
        profile is recorded only for the trial that is accepted.
        """
        result = self.loop_model.solve(inlet, step.dt, P_outlet)
        return self._record_loop_state(
            inlet,
            P_inlet=result.P_inlet,
            h_outlet=result.h_outlet,
            P_outlet=result.P_outlet,
            T_inlet=result.T_inlet,
            T_outlet=result.T_outlet,
        )

    def snapshot_convergence_state(self) -> Any:
        """Deep-copy the loop's own ``state`` and the model's (the model restarts each trial from its accepted state)."""
        return {"loop": copy.deepcopy(self.state), "model": copy.deepcopy(self.loop_model.state)}

    def restore_convergence_state(self, snapshot: Any) -> None:
        """Restore the loop's own ``state`` and the model's from a ``snapshot_convergence_state()`` result."""
        self.state = copy.deepcopy(snapshot["loop"])
        self.loop_model.state = copy.deepcopy(snapshot["model"])

    def accept_timestep(self) -> None:
        """Keep the model's last trial for this timestep, and work out the loop's friction from its well profile.

        A loop model's pressures mix the gravity head with friction, and the
        contract reports no friction on its own, so tango works out the loop's
        wall friction from the profile the model reports
        (``profile_friction_loss_Pa``), which the wrapper's ``accept`` records.
        The loop carries one mass rate all round, so every element of the
        profile gets the accepted trial's. A model that reports no profile
        leaves the friction unknown (NaN); see ``startup_friction_loss_Pa``.
        """
        self.loop_model.accept()
        profile = self.loop_model.state
        s_nodes = profile.s_nodes.get_fresh()
        if not s_nodes:
            self.state.delta_p_friction.update(math.nan)
            return
        self.state.delta_p_friction.update(
            profile_friction_loss_Pa(
                s_nodes,
                profile.P_nodes.get_fresh(),
                profile.h_nodes.get_fresh(),
                [self.state.mass_rate.get_fresh()] * (len(s_nodes) - 1),
                diameter=self.injection_well.diameter,
                roughness=self.injection_well.pipe_roughness,
                friction_model=self.friction_model,
                common=self.common,
            ),
        )

    def startup_friction_loss_Pa(self) -> float:
        """The loop's wall friction on its first step (Pa), worked out from the module's well profile.

        Raises:
            ConfigError: The module reports no well profile, so the friction
                that sizes the pump starting the circuit's flow is unknown.
        """
        friction = super().startup_friction_loss_Pa()
        if math.isnan(friction):
            raise ConfigError(
                f"grouped_subsurface: the {self.module} module reports no well profile, so tango cannot work "
                "out the loop's friction to size the pump that starts the circuit's flow. Set the economic "
                "component's startup_pump_sizing to none, or use a module that reports a well profile.",
            )
        return friction

    def _state_history_pairs(self) -> list[tuple[Any, Any]]:
        """Add the model's ``(state, history)`` pair to the loop's own."""
        pairs = super()._state_history_pairs()
        pairs.append((self.loop_model.state, self.loop_model.history))
        return pairs
