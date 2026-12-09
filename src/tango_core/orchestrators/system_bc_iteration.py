# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""SystemBCIteration — convergence-loop orchestrator for tango.

Auto-selected when sim_config.injection_mode is present in the input file.

━━━ What this solver is doing ━━━

Each sync interval (with a single subsystem, each timestep) solves the
closed circuit (injection well -> reservoir or loop -> production well(s)
-> surface -> back to the injection well) at a fixed mass rate and
injection wellhead pressure, both from the config. The circuit's one
unknown is the injection temperature/enthalpy: the surface plant's outlet
becomes the injection well's inlet, so ``_converge_injection_enthalpy``
re-solves the circuit until that enthalpy stops moving.

With several subsystems, each pass of that loop solves every subsystem
through all its steps in the interval (see ``SystemDirect``), and the
injection enthalpy is one value for the whole interval: the circuit entry
holds it over each of its steps, and the loop converges it to the surface
plant's outlet enthalpy averaged over the interval. ``time_stepping.sync``
therefore cannot set a rule for the edge into the circuit entry.

One exception to the fixed injection pressure: a ``grouped_subsurface`` at
the circuit entry fixes the production wellhead pressure instead
(``target_extraction_pressure``) and solves for the injection pressure it
needs (see ``tango_core.components.well.grouped_subsurface``'s "Boundary
conditions"). Right after it solves, each pass sets the surface plant's
injection pressure to that value (``SurfaceComponent.set_injection_pressure``),
so the plant delivers it in the same pass, and the loop is converged only
once that pressure has also stopped moving (``_DP_INJECTION_TOL``). The
surface plant's configured ``injection_pressure`` is then only the first
timestep's starting guess.

Two independent sub-problems — do not conflate:

1. **Injection enthalpy (this loop)** — converges the surface outlet's
   enthalpy fed back into the injection well.
2. **Production pump (inner loop, inside the production well)** — finds the
   pump pressure rise needed to lift the produced fluid to
   ``target_extraction_P`` at the surface inlet.

``MANUAL_FRACKING_CHECK`` then compares the solved state against both
fracking limit, by pressure and by flow (see ``InjectionPolicy``), and raises
``FrackingViolationError`` on a violation; ``MANUAL`` doesn't check. There
is no mode that adjusts pressure or flow toward a fracking threshold:
finding a good operating point is an optimization question (LCOE vs.
power), answered by the ``opt_*`` applications with fracking as a search
constraint. See ``InjectionPolicy`` (``tango_core.core.policies``).

━━━ Planned: inner pump loop ━━━

The old BC_calculator had a hardcoded 5-iteration loop for pump_dp with a
``d(P_out)/d(P_in) ≈ 1`` assumption and silent failure on phase-boundary
crossings.  Replace with a convergence-based loop::

    for pump_iter in range(MAX_PUMP_ITER):  # MAX_PUMP_ITER = 50
        try:
            pump.solve(inlet_P=prod_well.outlet_P + pump_dp, ...)
        except SaturationError:
            pump_dp += (target - pump.outlet_P)
            continue  # also halve step on boundary-crossing
        dp_error = target - pump.outlet_P
        if abs(dp_error) / target < PUMP_TOLERANCE:
            break
        pump_dp += dp_error
    else:
        raise ConvergenceError(...)
"""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any

from tango_core.components.reservoir.base import ReservoirComponent
from tango_core.components.surface.base import SurfaceComponent
from tango_core.components.well.base import WellComponent
from tango_core.components.well.grouped_subsurface import GroupedSubsurfaceComponent
from tango_core.core import fluid_utils
from tango_core.core.accelerators import aitken_relax
from tango_core.core.constants import PA_TO_MPA, W_TO_MW
from tango_core.core.errors import ConfigError, ConvergenceError, CoolPropError, FrackingViolationError
from tango_core.core.fluid_state import FluidState
from tango_core.core.mass_rate import ConstantMassRate, MassRateSchedule, as_mass_rate
from tango_core.core.policies import InjectionPolicy
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import SyncInterval, TimeStepping, time_weighted_mean
from tango_core.orchestrators.system_direct import SystemDirect

if TYPE_CHECKING:
    from tango_core.components.economic.base import EconomicComponent
    from tango_core.core.component import FlowComponent

logger = logging.getLogger(__name__)


# Inner injection-enthalpy convergence tolerance: an ABSOLUTE change in the
# surface outlet's specific enthalpy between iterations. Absolute, not
# relative, because h's zero point is an arbitrary reference state that
# differs between fluids. Enthalpy, not temperature, because near a fluid's
# critical point T can stop moving while h is still off by kJ/kg.
_DH_SURFACE_TOL: float = 1_000.0  # J/kg
# Injection-pressure convergence tolerance, for a circuit entry that solves
# for its own injection pressure (grouped_subsurface): an ABSOLUTE change in
# that pressure between passes. dh = dP/rho, so for liquid water 1 kPa moves
# the enthalpy by about 1 J/kg, far inside _DH_SURFACE_TOL.
_DP_INJECTION_TOL: float = 1_000.0  # Pa
_INJECTION_T_FLOOR = 275  # K reset for an injection temperature that drops below freezing point. although this is very unlikely to happen

# Relative tolerance for the mass rate returning to the circuit entry to count
# as unchanged (see _check_mass_rate_conserved). Every component passes the
# mass rate through unchanged, so this only needs to absorb float noise.
_MASS_RATE_REL_TOL: float = 1e-9

# Default for max_inner_iterations (see SystemBCIteration.__init__).
DEFAULT_MAX_INNER_ITER: int = 20


class SystemBCIteration(SystemDirect):
    """Convergence-loop orchestrator for injection-pressure BC iteration.

    Subclasses ``SystemDirect``, reusing its component ordering/wiring
    (``self._ordered``, ``_pending_inlets``/``_record_outlet``/``_next_inlet``)
    as the building block.
    Each timestep runs an injection-enthalpy convergence loop
    (``_converge_injection_enthalpy``) that re-solves the whole circuit every
    iteration; ``MANUAL_FRACKING_CHECK`` then checks the result against both
    fracking limit. The choice between ``SystemDirect`` and this class is a topology
    question (does this graph declare a circuit with a BC variable to solve
    for at all), not a duplicate encoding of policy.

    Components are executed in ascending ``component_idx`` order each
    iteration. The injection well (idx 0) is solved first; the circuit
    continues through reservoir → production wells → surface → back to
    injection well.

    Args:
        components: Named components keyed by YAML name.
        time_stepping: The run's subsystems, grids, and sync rules
            (``SimConfig.time_stepping_for()``).
        mass_rate: Mass flow rate (kg/s) — from ``sim_config.mass_rate``: a
            number, or a scheme from ``tango_core.core.mass_rate``. Each
            sync interval runs at its time average over the interval.
        bc_checkpoint_idx: ``component_idx`` of the boundary-condition
            checkpoint component (the surface) — from
            ``sim_config.bc_checkpoint_idx``. Used to look up the surface via
            ``_find_surface()`` for circuit-seeding and convergence checks.
        policy: Injection control policy (default ``MANUAL``).
        max_inner_iterations: Maximum iterations for the injection-
            temperature convergence loop (``_converge_injection_enthalpy``, used by
            ``MANUAL``/``MANUAL_FRACKING_CHECK``). Raises ``ConvergenceError``
            if exhausted without converging.
        economic: Optional economic component — see ``SystemDirect.__init__``.

    """

    def __init__(
        self,
        components: dict[str, FlowComponent],
        time_stepping: TimeStepping,
        mass_rate: float | ConstantMassRate | MassRateSchedule,
        bc_checkpoint_idx: int,
        policy: InjectionPolicy = InjectionPolicy.MANUAL,
        max_inner_iterations: int = DEFAULT_MAX_INNER_ITER,
        economic: EconomicComponent | None = None,
    ) -> None:
        """Initialize the base single-pass engine, then store BC-specific state.

        See the class docstring for the meaning of each argument.

        Args:
            components: Named components keyed by YAML name.
            time_stepping: The run's subsystems, grids, and sync rules.
            mass_rate: Mass flow rate (kg/s), or its scheme.
            bc_checkpoint_idx: ``component_idx`` of the boundary-condition
                checkpoint component (the surface).
            policy: Injection control policy.
            max_inner_iterations: Maximum iterations for the injection-
                temperature convergence loop.
            economic: Optional economic component — see ``SystemDirect.__init__``.

        Raises:
            ConfigError: See ``SystemDirect.__init__``; also a
                ``time_stepping.sync`` rule for the edge into the circuit
                entry, whose inlet this loop converges instead.

        """
        super().__init__(components, time_stepping=time_stepping, economic=economic)
        entry = self._by_idx.get(0)
        if entry is not None and len(self._subsystems) > 1:
            entry_subsystem = next(name for name, members in self._subsystems if entry in members)
            for key in time_stepping.sync:
                if time_stepping.edge(key)[1] == entry_subsystem:
                    raise ConfigError(
                        f"sim_config.time_stepping.sync gives a rule for {key!r}, the edge into the circuit "
                        "entry; with injection_mode set, that inlet is the converged injection stream, one "
                        "value per sync interval, and takes no sync rule.",
                    )
        self.mass_rate_scheme = as_mass_rate(mass_rate)
        self.mass_rate = self.mass_rate_scheme.mean_over(self.intervals[0].t_start, self.intervals[0].t_end)
        """The current sync interval's mass flow rate (kg/s), set at the start of each interval."""
        self.bc_checkpoint_idx = bc_checkpoint_idx
        self.policy = policy
        self.max_inner_iterations = max_inner_iterations

    def _find_surface(self) -> SurfaceComponent | None:
        """Return the BC-checkpoint component (surface), or None if absent."""
        component = self._by_idx.get(self.bc_checkpoint_idx)
        if component is None or not isinstance(component, SurfaceComponent):
            return None
        return component

    def _find_reservoir(self) -> ReservoirComponent | None:
        """Return the circuit's reservoir component, or None if absent.

        Duck-typed via ``isinstance`` against the abstract ``ReservoirComponent``
        base, same pattern as ``_find_surface`` — works for any concrete
        reservoir type (today just ``LumpedReservoir``), not one hardcoded
        class. A topology with no reservoir at all (e.g. AGS's closed loop)
        legitimately has no fracking physics to check; callers must treat
        ``None`` as "nothing to check," not an error.
        """
        for component in self._ordered:
            if isinstance(component, ReservoirComponent):
                return component
        return None

    def _find_circuit_entry(self) -> FlowComponent | None:
        """Return the circuit-entry component (``component_idx == 0``), or None if absent.

        The circuit entry is where each timestep's solve pass starts and
        what the converged injection stream feeds: an injection well, or a
        component covering the whole subsurface loop (``grouped_subsurface``).
        """
        return self._by_idx.get(0)

    def _check_mass_rate_conserved(self, circuit_entry: FlowComponent) -> None:
        """Raise if the stream wired back to the circuit entry no longer carries ``self.mass_rate``.

        The circuit entry's mass rate is pinned once per timestep
        (``_set_circuit_entry_mass_rate``), but each later pass feeds the
        last component's outlet, mass rate included, back into it. Every
        component is assumed to conserve mass; one that doesn't would
        silently change the injected rate on every pass, so this fails
        loudly instead.

        Raises:
            ConfigError: The returning mass rate differs from ``self.mass_rate``.
        """
        returned = self._next_inlet(circuit_entry).mass_rate.get_fresh()
        if not math.isclose(returned, self.mass_rate, rel_tol=_MASS_RATE_REL_TOL):
            raise ConfigError(
                f"The stream returning to the circuit entry carries {returned:.6g} kg/s, but "
                f"sim_config.mass_rate is {self.mass_rate:.6g} kg/s: a component in this circuit "
                "does not conserve mass. A mass flow rate that varies around the circuit "
                "(e.g. fluid lost to the rock) is not supported.",
            )

    def _check_fracking(self, reservoir: ReservoirComponent, inj_well: WellComponent) -> None:
        """Raise ``FrackingViolationError`` if the reservoir's fracking limit is exceeded, by pressure or by flow.

        Checks the limit both ways (see ``InjectionPolicy``'s class
        docstring): pressure-induced (``inj_well.outlet.P`` vs.
        ``fluid_utils.target_reservoir_pressure()``) and flow-induced
        (``self.mass_rate`` vs. ``fluid_utils.fracking_flow()``). Called
        against whatever state the circuit is in *right now* — callers are
        responsible for calling this only once a pass has actually been
        solved (``inj_well.outlet`` populated).

        Args:
            reservoir: The circuit's reservoir component.
            inj_well: The circuit's injection well (``component_idx == 0``).

        Raises:
            FrackingViolationError: If the limit is exceeded either way.

        """
        inj_outlet_P = inj_well.outlet.P.get_fresh()
        p_res_in_no_frack = fluid_utils.target_reservoir_pressure(
            reservoir.hydro_static_pressure,
            reservoir.over_pressure_percentage,
        )
        if p_res_in_no_frack < inj_outlet_P:
            raise FrackingViolationError(
                f"Pressure-induced fracking: injection well outlet pressure "
                f"({inj_outlet_P * PA_TO_MPA:.4g} MPa) exceeds the reservoir "
                f"fracking threshold ({p_res_in_no_frack * PA_TO_MPA:.4g} MPa).",
            )

        well_spacing = getattr(reservoir, "well_spacing", None)
        fluid_name = getattr(getattr(inj_well, "common", None), "fluid_name", None)
        backend = getattr(getattr(inj_well, "common", None), "coolprop_backend", None)
        if well_spacing is None or fluid_name is None or backend is None:
            # No known way to compute the flow-induced threshold for this
            # reservoir/well combination — skip rather than guess. Every
            # concrete reservoir type today (LumpedReservoir) declares
            # well_spacing, and every concrete well type declares common.
            return
        inj_outlet_state = FluidState.with_HP(
            fluid_name,
            inj_well.outlet.h.get_fresh(),
            inj_outlet_P,
            backend,
        )
        max_flow = fluid_utils.fracking_flow(
            thickness=reservoir.thickness,
            permeability=reservoir.permeability,
            hydro_static_pressure=reservoir.hydro_static_pressure,
            over_pressure_percentage=reservoir.over_pressure_percentage,
            well_spacing=well_spacing,
            wellbore_diameter=inj_well.diameter,
            mu=inj_outlet_state.mu,
            rho=inj_outlet_state.rho,
        )
        if self.mass_rate > max_flow:
            raise FrackingViolationError(
                f"Flow-induced fracking: mass rate ({self.mass_rate:.3g} kg/s) exceeds "
                f"the reservoir fracking threshold ({max_flow:.3g} kg/s).",
            )

    def _seed_circuit_inlet(self) -> None:
        """Seed the circuit-first component's inlet on the very first timestep.

        The circuit is cut at the injection well (component_idx=0), which reads
        from the previous timestep's surface outlet.  On the very first pass
        there is no prior surface outlet, so we pre-populate
        ``self._pending_inlets[0]`` with cold injection conditions derived
        from the surface config.

        Injection well is solved first, and on timestep 0 the surface outlet
        has not yet been computed, so the cold initial guess is used.

        Guarded by ``0 not in self._pending_inlets`` — component_idx 0 gets an
        entry either from this seed (once, ever) or from the circuit's own
        wraparound wiring (every pass thereafter, via ``_record_outlet``);
        this checks which of those has already happened, replacing the old
        stored-field design's ``inj_well.inlet.mass_rate == 0.0`` heuristic
        (fragile — a real mass rate could coincidentally be 0.0) with an
        exact "has this ever been wired" check.
        """
        surface = self._find_surface()

        if 0 in self._pending_inlets:
            return
        inj_well = self._by_idx.get(0)
        if inj_well is None:
            return

        T = surface.common.surface_temperature if surface is not None else 280

        P = (
            getattr(surface, "injection_pressure", surface.common.surface_pressure)
            if surface is not None
            else 950_000  # NOTE: arbitrary default surface pressure Pa
        )
        # The configured cold-start condition is a temperature; convert it to
        # the stream's enthalpy once, here, with the circuit fluid's own backend.
        common = surface.common if surface is not None else inj_well.common  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]
        h = FluidState.with_PT(common.fluid_name, P, T, common.coolprop_backend).H
        self._pending_inlets[0] = Stream.fresh(h=h, P=P, mass_rate=self.mass_rate)

    def _set_circuit_entry_enthalpy(self, h: float) -> None:
        """Overwrite ``self._pending_inlets[0]``'s enthalpy, preserving P/mass rate.

        This is how the injection-enthalpy loop hands its next guess to the
        injection well: the well's ``solve()`` reads its inlet from this
        stream, so a guess written anywhere else never reaches it.
        """
        current = self._pending_inlets.get(0, Stream.fresh())
        self._pending_inlets[0] = Stream.fresh(
            h=h,
            P=current.P.get_fresh(),
            mass_rate=current.mass_rate.get_fresh(),
        )

    def _set_circuit_entry_mass_rate(self, mass_rate: float) -> None:
        """Overwrite ``self._pending_inlets[0]``'s mass rate, preserving h/P.

        Used everywhere the old stored-field design did
        ``inj_well.inlet.mass_rate = value`` directly: h/P for
        component_idx 0 come from the circuit's own wraparound wiring (the
        surface's outlet, via ``_record_outlet``) or the initial cold-start
        seed — never reassigned here — while mass rate is independently
        pinned to the configured operating value every timestep.
        """
        current = self._pending_inlets.get(0, Stream.fresh())
        self._pending_inlets[0] = Stream.fresh(
            h=current.h.get_fresh(),
            P=current.P.get_fresh(),
            mass_rate=mass_rate,
        )

    # ------------------------------------------------------------------
    # Timestep execution
    # ------------------------------------------------------------------

    def run_interval(self, i: int) -> None:
        """Execute one sync interval according to ``self.policy``.

        Args:
            i: Zero-based sync interval index.

        Raises:
            ConfigError: If the circuit has no injection well.
            FrackingViolationError: If the fracking limit is exceeded
                (``MANUAL_FRACKING_CHECK`` only).

        """
        from tango_core.components.well.base import WellComponent

        self._seed_circuit_inlet()
        surface: SurfaceComponent | None = self._find_surface()
        circuit_entry = self._find_circuit_entry()

        if circuit_entry is None:
            raise ConfigError(
                "Need a circuit-entry component (component_idx 0) to converge injection enthalpy",
            )

        interval = self.intervals[i]
        self.mass_rate = self.mass_rate_scheme.mean_over(interval.t_start, interval.t_end)
        self._set_circuit_entry_mass_rate(self.mass_rate)

        # Snapshot every component's convergence-sensitive state (see
        # Component.snapshot_convergence_state's docstring) as it stood
        # at the end of the PREVIOUS sync interval, before this
        # interval solves anything. Every iteration below restores this
        # SAME snapshot first, so every re-solve attempt asks the same
        # question — "given last interval's real state, what does this
        # interval look like with THIS iteration's injection-T guess" —
        # rather than accumulating across attempts.
        snapshot = {c.component_idx: c.snapshot_convergence_state() for c in self._ordered}

        if surface is not None:
            try:
                self._converge_injection_enthalpy(circuit_entry, surface, snapshot, interval)
            except CoolPropError as exc:
                raise CoolPropError(f"""
Sync interval: {i}
Time: {interval.t_start:.6g} s to {interval.t_end:.6g} s
{exc}
                                    """) from exc

        if self.policy == InjectionPolicy.MANUAL_FRACKING_CHECK:
            # Single pass already ran above (same as MANUAL) — check both
            # fracking directions against the result. No pre-emptive
            # correction: a violation raises, it does not get nudged
            # back under the threshold and silently re-solved (see
            # FrackingViolationError's docstring).
            reservoir = self._find_reservoir()
            if reservoir is not None and isinstance(circuit_entry, WellComponent):
                self._check_fracking(reservoir, circuit_entry)

    def _converge_injection_enthalpy(
        self,
        circuit_entry: FlowComponent,
        surface: SurfaceComponent,
        snapshot: dict[int, Any],
        interval: SyncInterval,
    ) -> None:
        """Converge the injection enthalpy, re-solving the whole circuit every iteration.

        Every component in the circuit — reservoir included, no exceptions —
        is restored to its end-of-previous-timestep snapshot and genuinely
        re-solved on every iteration. This matters physically: the
        reservoir's real output
        (via the production wellhead) does reach back to influence the
        converged injection state. The condenser branch's own outlet
        state (T/P/enthalpy) is pinned, but the mass flow through it is
        not — the separator's flash fraction depends on the actual
        wellhead-fed inlet enthalpy, so both branches carry wellhead
        effects into the merge (the liquid branch through its state, the
        condenser branch through its mass weight).

        Each iteration: restore every component from ``snapshot`` (so this
        iteration starts from "state as committed at the end of the
        previous timestep," not from whatever the last iteration left
        behind), solve the whole circuit in order, wire streams as usual.
        A ``grouped_subsurface`` circuit entry solves for the injection
        pressure; right after it solves, the surface plant's injection
        pressure is set to that value, so the plant delivers it in the same
        pass, and the loop also waits for that pressure to settle within
        ``_DP_INJECTION_TOL`` (see the module docstring).
        The injection well solves from its inlet stream
        (``self._pending_inlets[0]``): the previous timestep's surface
        outlet on the first iteration, then the Aitken-relaxed guess. The
        loop is converged once the surface outlet ``h`` differs by less than
        ``_DH_SURFACE_TOL`` from the enthalpy the injection well actually
        solved from, so the committed iteration closes the loop to within
        that tolerance.

        Args:
            circuit_entry: Circuit-entry component (``component_idx == 0``),
                e.g. the injection well.
            surface: Surface component (last in solve order).
            snapshot: Per-``component_idx`` result of
                ``Component.snapshot_convergence_state()``, captured once
                before this loop starts.
            interval: The sync interval every subsystem steps through.

        Raises:
            ConvergenceError: If ``self.max_inner_iterations`` is exhausted
                without the injection enthalpy settling within
                ``_DH_SURFACE_TOL``. Not converging is treated as a hard
                failure, not a warning — silently continuing on an
                unconverged state would let a physically-inconsistent
                timestep pass as if it were a real answer.
            ConfigError: A pass returns a different mass rate to the
                circuit entry than ``self.mass_rate`` (see
                ``_check_mass_rate_conserved``).

        """
        r_prev = None
        delta_prev = None
        # The enthalpy the circuit entry solves from on this iteration.
        h_inj_used: float = self._next_inlet(circuit_entry).h.get_fresh()

        for inner_iter in range(self.max_inner_iterations):
            retry_below_freezing = False
            # The injection pressure the circuit entry solves from on this pass.
            P_inj_used = self._next_inlet(circuit_entry).P.get_fresh()
            for component in self._ordered:
                component.restore_convergence_state(snapshot[component.component_idx])
            try:
                self._solve_interval(interval)
            except CoolPropError as exc:
                if "Tmelt" not in str(exc):
                    raise CoolPropError(f"""
                    Converge Injection Enthalpy Iteration: {inner_iter}
                    {exc}
                    """) from exc
                logger.warning(
                    "Converge Injection Enthalpy Iteration %d: injection-h guess "
                    "%.1f J/kg drove the circuit below water's freezing point; resetting "
                    "to the enthalpy at %.1f K and retrying.",
                    inner_iter,
                    h_inj_used,
                    _INJECTION_T_FLOOR,
                )
                retry_below_freezing = True
                common = surface.common
                h_inj_used = FluidState.with_PT(
                    common.fluid_name,
                    self._next_inlet(circuit_entry).P.get_fresh(),
                    _INJECTION_T_FLOOR,
                    common.coolprop_backend,
                ).H
                self._set_circuit_entry_enthalpy(h_inj_used)
                # The reset is a jump, not a relaxation step, so the
                # residual and factor from before it would give Aitken
                # a meaningless secant; restart its history instead.
                r_prev = None
                delta_prev = None

            if retry_below_freezing:
                continue

            self._check_mass_rate_conserved(circuit_entry)

            pressure_settled = True
            if isinstance(circuit_entry, GroupedSubsurfaceComponent):
                pressure_settled = (
                    abs(circuit_entry.required_injection_pressure() - P_inj_used) < _DP_INJECTION_TOL
                )

            h_surface_out = self._surface_outlet_enthalpy(surface, circuit_entry)
            if abs(h_surface_out - h_inj_used) < _DH_SURFACE_TOL and pressure_settled:
                logger.debug(
                    "h-convergence finished: inner iter %d, h_inj =%.1f J/kg, dh=%.1f J/kg",
                    inner_iter + 1,  # e.g. print 1 when `inner_iter` is 0
                    h_surface_out,
                    abs(h_surface_out - h_inj_used),
                )
                return None

            # _record_outlet has already wired the surface outlet into the
            # injection well's inlet; replace its h with the relaxed guess.
            h_inj_used, r_prev, delta_prev = aitken_relax(
                iteration=inner_iter,
                x_tilde=h_surface_out,
                x_prev=h_inj_used,
                r_prev=r_prev,
                delta_prev=delta_prev,
            )
            self._set_circuit_entry_enthalpy(h_inj_used)

        else:
            raise ConvergenceError(
                f"h-convergence: max inner iterations ({self.max_inner_iterations}) "
                f"reached without convergence (final dh="
                f"{abs(surface.outlet.h.get_fresh() - h_inj_used):.1f} "
                f"J/kg > tol={_DH_SURFACE_TOL:.1f} J/kg)",
            )

    def _after_solve(self, component: FlowComponent) -> None:
        """Hand a ``grouped_subsurface``'s required injection pressure to the surface plant, in the same pass."""
        surface = self._find_surface()
        if surface is not None and isinstance(component, GroupedSubsurfaceComponent):
            surface.set_injection_pressure(component.required_injection_pressure())

    def _surface_outlet_enthalpy(self, surface: SurfaceComponent, circuit_entry: FlowComponent) -> float:
        """The surface plant's outlet enthalpy over this pass's interval, which the injection enthalpy converges to.

        The time-weighted mean over the surface plant's steps in the
        interval, when it takes several and sends them across to the
        circuit entry's subsystem; otherwise its one outlet enthalpy.
        """
        sent = self._sent.get(circuit_entry.component_idx, [])
        if len(sent) < 2:  # one sent stream is the outlet itself
            return surface.outlet.h.get_fresh()
        return time_weighted_mean([stream.h.get_fresh() for _, stream in sent], [step.dt for step, _ in sent])

    def _after_interval(self, i: int) -> None:
        """Log a one-line per-interval summary; called by the inherited ``run()`` loop."""
        self._log_timestep_summary(i)

    def run(self) -> None:
        """Execute the full simulation (all sync intervals).

        Logs a startup line, then delegates the interval loop to
        ``SystemDirect.run()`` (inherited), which calls ``_after_interval``
        for the per-interval summary.
        """
        logger.info(
            "SystemBCIteration: %d sync intervals to %.6g s, mass_rate=%s",
            len(self.intervals),
            self.intervals[-1].t_end,
            f"{self.mass_rate:.1f} kg/s" if self.mass_rate_scheme.is_constant else "per schedule",
        )
        super().run()

    def _log_timestep_summary(self, t: int) -> None:
        """Emit a one-line INFO summary for a completed sync interval.

        Duck-typed against ``surface.state`` rather than a specific concrete
        class — ``SurfaceComponent`` doesn't mandate a state shape, so this
        degrades gracefully (NaN) for any surface type missing one of these
        fields instead of hardcoding a class-specific isinstance check.
        """
        surface = self._find_surface()
        if surface is None:
            return
        state = getattr(surface, "state", None)
        net_power = getattr(state, "net_power_W", None)
        net_thermal = getattr(state, "net_thermal_W", None)
        p_outlet = getattr(state, "P_outlet", None)
        t_inlet = getattr(state, "T_inlet", None)
        power_mw = net_power.get_fresh() * W_TO_MW if net_power is not None else float("nan")
        thermal_mw = net_thermal.get_fresh() * W_TO_MW if net_thermal is not None else float("nan")
        P_inj = p_outlet.get_fresh() if p_outlet is not None else float("nan")
        # T_prod: the production T arriving at the surface — read from the
        # surface's OWN state.T_inlet (derived from the arriving inlet's (h, P),
        # see FlowComponent.solve()'s docstring), not a `surface.inlet` field —
        # `inlet` is no longer a stored Component field.
        T_prod = t_inlet.get_fresh() if t_inlet is not None else float("nan")
        logger.info(
            "t=%3d | T_prod=%.1f K | P_inj=%.4g MPa | net_power=%.3f MW | net_thermal=%.3f MW",
            t,
            T_prod,
            P_inj * PA_TO_MPA,
            power_mw,
            thermal_mw,
        )
