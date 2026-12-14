# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Fractured-reservoir component for tango: Gringarten et al. (1975) heat extraction.

GringartenReservoir models an Enhanced Geothermal System (EGS) as a set of
identical, parallel, planar fractures in impermeable hot rock, after
Gringarten, Witherspoon & Ohnishi (1975). Fluid flows from the injector to
the producer through the fractures; heat reaches it only by conduction
through the rock, perpendicular to the fracture faces.

Geometry (doublet):
    Each of ``fracture_count`` fractures is ``fracture_height`` high and
    ``well_spacing`` long in the flow direction, so each face has area
    A = fracture_height · well_spacing. Adjacent fractures are ``fracture_spacing``
    apart; the plane halfway between two fractures is a no-flux boundary, so
    each fracture draws heat from a rock slab of half-width
    x_E = fracture_spacing / 2 on each side.

Temperature model:
    With mass rate ṁ_f = ṁ / fracture_count per fracture, fluid heat capacity
    c_w, and rock conductivity k_R, density ρ_R, heat capacity c_R and
    diffusivity α_R = k_R / (ρ_R · c_R)::

        β     = 2 · √(k_R · ρ_R · c_R) · A / (ṁ_f · c_w)      (s^½)
        t_D   = t / β²
        x_ED  = (x_E / √α_R) / β

    The outlet drawdown for a unit step in injection temperature at t = 0 is
    ``T_WD(t_D) = (T_R − T_out) / (T_R − T_inj)``, whose Laplace transform in
    t_D is (Gringarten et al. 1975, with heat storage in the fracture fluid
    and conduction along the flow direction neglected)::

        T̄_WD(s) = exp(−√s · tanh(x_ED · √s)) / s

    Widely spaced fractures (x_ED → ∞) reduce to the single-fracture
    solution ``T_WD = erfc(1 / (2√t_D))``.

Varying injection temperature:
    The injection temperature changes from step to step. The model is linear
    in temperature, so the outlet drawdown is the Duhamel superposition of
    one unit response per change in the injection-temperature deficit
    d_j = T_R − T_inj,j, held constant over step j::

        T_R − T_out(t) = Σ_j (d_j − d_{j−1}) · T_WD((t − t_j) / β²),   d_{−1} = 0

    The outlet temperature reported for a step is the average over the step,
    taken exactly from the integral of the unit response
    (``integrated_drawdown``), so the energy the plant receives over a step
    is the energy the model extracts in it. Every term is evaluated with the
    current step's β and x_ED.

Pressure model (parallel-plate flow along each fracture):
    Each fracture is an open slot of hydraulic aperture w, height H and
    length L = ``well_spacing``, and its flow follows the cubic law,
    Q = w³ · H · ΔP / (12 · μ · L). With ``fracture_count`` = N fractures in
    parallel carrying the mass rate ṁ together::

        Z  = 12 · μ · L / (ρ · N · w³ · H)
        ΔP = ṁ · Z

    The flow is taken as linear over the full fracture height from injector
    to producer; the converging flow near each wellbore is neglected.

References:
    Heat extraction from parallel fractures: Gringarten, Witherspoon &
    Ohnishi (1975); see docs/SOURCES.md#gringarten1975.
    Numerical Laplace inversion (Euler algorithm): Abate & Whitt (1995); see
    docs/SOURCES.md#abatewhitt1995.
    Cubic law for flow between parallel plates: Witherspoon et al. (1980);
    see docs/SOURCES.md#witherspoon1980.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar

import numpy as np
import numpy.typing as npt
from pydantic import Field, PositiveFloat, PositiveInt

from tango_core.components.reservoir.base import ReservoirComponent
from tango_core.components.reservoir.wellpattern_impedance import WellPattern
from tango_core.core.costs import FRICTION_LOSS_QUANTITY
from tango_core.core.errors import ConfigError
from tango_core.core.fluid_state import FluidState
from tango_core.core.fluid_utils import (
    fluid_cp,
    fluid_density,
    fluid_enthalpy,
    fluid_viscosity,
)
from tango_core.core.locked_state import LockedState
from tango_core.core.specs import Common
from tango_core.core.state_methods import StateMethods
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import TimeStep

if TYPE_CHECKING:
    from tango_core.core.costs import CostContext, CostItem, DrillingQuantity, SizingBasis

# ---------------------------------------------------------------------------
# Gringarten (1975) unit response, inverted numerically
# ---------------------------------------------------------------------------

EULER_DISCRETIZATION_PARAMETER: float = 18.4
"""Abate & Whitt (1995) ``A``: the Bromwich line sits at Re(s) = A / (2t). The
discretization error is about ``exp(-A)``, ~1e-8 here."""
EULER_TERMS: int = 30
"""Abate & Whitt (1995) ``n``: terms summed before Euler acceleration."""
EULER_AVERAGED_TERMS: int = 15
"""Abate & Whitt (1995) ``m``: binomially averaged partial sums. With ``n`` = 30
this reaches the ~3e-8 discretization floor for dimensionless half-spacings from
0.005 up to the single-fracture limit."""

_EULER_K = np.arange(EULER_TERMS + EULER_AVERAGED_TERMS + 1)
"""Index k of each term on the Bromwich line, shared by every evaluation."""
_EULER_SIGNS = np.where(_EULER_K % 2 == 0, 1.0, -1.0)
_EULER_SIGNS[0] = 0.5
"""(-1)^k, the alternating sign of each term; the k = 0 term is halved (trapezoidal rule)."""
_EULER_WEIGHTS = (
    np.array(
        [math.comb(EULER_AVERAGED_TERMS, j) for j in range(EULER_AVERAGED_TERMS + 1)],
        dtype=float,
    )
    / 2.0**EULER_AVERAGED_TERMS
)
"""Binomial weights averaging the last m + 1 partial sums (Euler summation)."""


def drawdown_transform(
    s: npt.NDArray[np.complex128],
    dimensionless_half_spacing: float,
) -> npt.NDArray[np.complex128]:
    """Laplace transform of the integrated unit drawdown, ``exp(−√s · tanh(x_ED · √s)) / s²``.

    The extra ``1/s`` over Gringarten et al. (1975)'s ``T̄_WD`` integrates the
    response in time. ``tanh`` is written as ``(1 − e^{−2z}) / (1 + e^{−2z})``,
    which cannot overflow for Re(z) > 0, true for every ``s`` with Re(s) > 0.

    Args:
        s: Laplace variable(s), each with a positive real part.
        dimensionless_half_spacing: x_ED, the fracture half-spacing over √α_R, divided by β.

    Returns:
        The transform at each ``s``.
    """
    root = np.sqrt(s)
    decay = np.exp(-2.0 * dimensionless_half_spacing * root)
    tanh = (1.0 - decay) / (1.0 + decay)
    result: npt.NDArray[np.complex128] = np.exp(-root * tanh) / s**2
    return result


def integrated_drawdown(
    dimensionless_time: npt.NDArray[np.float64],
    dimensionless_half_spacing: float,
) -> npt.NDArray[np.float64]:
    """Time integral of the Gringarten et al. (1975) unit outlet drawdown, ``∫₀^t_D T_WD dτ``.

    Inverts ``drawdown_transform`` with the Euler algorithm of Abate & Whitt
    (1995), which samples only the Bromwich line Re(s) > 0. The singularities
    of ``tanh(x_ED · √s)`` lie on the negative real axis, so the samples stay
    away from them however closely the fractures are spaced. The integral is
    continuous where ``T_WD`` itself becomes a sharp front, which keeps the
    inversion accurate to ~3e-8 · t_D.

    Args:
        dimensionless_time: t_D values, each ≥ 0.
        dimensionless_half_spacing: x_ED, positive.

    Returns:
        The integral at each t_D, between 0 and t_D; exactly 0 at t_D = 0.
    """
    times = np.asarray(dimensionless_time, dtype=float)
    result = np.zeros_like(times)
    positive = times > 0.0
    t = times[positive][:, np.newaxis]
    s = (EULER_DISCRETIZATION_PARAMETER + 2j * np.pi * _EULER_K) / (2.0 * t)
    terms = (
        (np.exp(EULER_DISCRETIZATION_PARAMETER / 2.0) / t)
        * _EULER_SIGNS
        * drawdown_transform(
            s,
            dimensionless_half_spacing,
        ).real
    )
    partial_sums = np.cumsum(terms, axis=1)[:, EULER_TERMS:]
    # An elementwise sum, not `@`: Apple's Accelerate BLAS raises spurious floating-point warnings on matmul.
    result[positive] = (partial_sums * _EULER_WEIGHTS).sum(axis=1)
    # The integral of a fraction between 0 and 1 lies between 0 and t_D; clip the ~1e-8 inversion noise.
    return np.clip(result, 0.0, times)


# ---------------------------------------------------------------------------
# State dataclass
# ---------------------------------------------------------------------------


def _ls(v: float = float("nan")) -> LockedState[float]:
    """Convenience: LockedState[float] starting stale with value ``v``."""
    ls: LockedState[float] = LockedState(v)
    ls.mark_stale()
    return ls


def _locked_series() -> LockedState[tuple[float, ...]]:
    """Convenience: LockedState holding an empty series, starting stale."""
    ls: LockedState[tuple[float, ...]] = LockedState(())
    ls.mark_stale()
    return ls


def _locked(value: bool) -> LockedState[bool]:
    """Convenience: LockedState[bool] starting stale with value ``value``."""
    ls: LockedState[bool] = LockedState(value)
    ls.mark_stale()
    return ls


@dataclass(frozen=True)
class GringartenReservoirState(StateMethods):
    """Full simulation state for one fractured-reservoir solve step.

    Every field is a ``LockedState``, writable once per solve. The
    orchestrator marks them all stale before each ``solve()`` and, when it
    re-solves within a timestep, restores the whole state first, so the two
    superposition series always extend the last converged step.
    """

    T_inlet: LockedState[float] = field(default_factory=_ls)
    """Inlet temperature from the injection well (K)."""
    P_inlet: LockedState[float] = field(default_factory=_ls)
    """Inlet pressure from the injection well (Pa)."""
    mass_rate: LockedState[float] = field(default_factory=_ls)
    """Mass flow rate through the reservoir, all fractures together (kg/s)."""
    T_reservoir_initial: LockedState[float] = field(default_factory=_ls)
    """Un-depleted geothermal temperature at reservoir depth (K)."""
    P_reservoir: LockedState[float] = field(default_factory=_ls)
    """Un-depleted reservoir pressure (Pa); see ``GringartenReservoir.P_initial``."""
    rho: LockedState[float] = field(default_factory=_ls)
    """Fluid density, averaged between inlet and previous outlet (kg/m3)."""
    mu: LockedState[float] = field(default_factory=_ls)
    """Fluid dynamic viscosity, averaged between inlet and previous outlet (Pa s)."""
    impedance: LockedState[float] = field(default_factory=_ls)
    """Fracture-flow impedance Z = 12 μ L / (ρ N w³ H) (Pa·s/kg). ΔP = ṁ·Z."""
    delta_p_darcy: LockedState[float] = field(default_factory=_ls)
    """Pressure drop across the reservoir, mass_rate times impedance (Pa); named
    as in ``LumpedReservoirState``, though here it is cubic-law fracture flow."""
    h_inlet: LockedState[float] = field(default_factory=_ls)
    """Specific enthalpy at inlet (J/kg)."""
    h_outlet: LockedState[float] = field(default_factory=_ls)
    """Specific enthalpy at outlet (J/kg), at T_outlet and P_outlet."""
    cp_fluid: LockedState[float] = field(default_factory=_ls)
    """Fluid heat capacity c_w used for heat transfer (J/(kg·K)): the enthalpy
    difference between rock and injection temperature at inlet pressure,
    divided by their temperature difference."""
    conduction_time_scale: LockedState[float] = field(default_factory=_ls)
    """β², the time unit of the dimensionless time t_D (s)."""
    dimensionless_half_spacing: LockedState[float] = field(default_factory=_ls)
    """x_ED: the fracture half-spacing's conduction time, relative to β (dimensionless)."""
    thermal_drawdown: LockedState[float] = field(default_factory=_ls)
    """T_reservoir_initial minus T_outlet, averaged over the step (K)."""
    T_outlet: LockedState[float] = field(default_factory=_ls)
    """Outlet temperature, averaged over the step (K)."""
    P_outlet: LockedState[float] = field(default_factory=_ls)
    """Outlet pressure (Pa)."""
    injection_step_starts: LockedState[tuple[float, ...]] = field(default_factory=_locked_series)
    """Start time of every step solved so far, this one last (s since the start of operation)."""
    injection_temperature_deficits: LockedState[tuple[float, ...]] = field(default_factory=_locked_series)
    """T_reservoir_initial minus the injection temperature, for each step in
    ``injection_step_starts`` (K). The superposition reads the whole series."""
    ever_solved: LockedState[bool] = field(default_factory=lambda: _locked(value=False))
    """Whether ``solve()`` has ever completed for this component instance.

    Read through ``get_stale()`` like every other field, because a
    reconstructed instance's ``LockedState`` status is always fresh; see
    ``LumpedReservoirState.ever_solved``."""

    def reset_cumulative(self) -> None:
        """Clear the superposition series (e.g. re-running from t=0 without reconstructing)."""
        for series in (self.injection_step_starts, self.injection_temperature_deficits):
            series.mark_stale()
            series.update(())
        super().reset_cumulative()


# ---------------------------------------------------------------------------
# History dataclass
# ---------------------------------------------------------------------------


@dataclass
class GringartenReservoirHistory:
    """Per-timestep history of the fractured reservoir's state, one list per ``GringartenReservoirState`` field."""

    T_inlet: list[float] = field(default_factory=list)
    """Per-timestep inlet temperature (K)."""
    P_inlet: list[float] = field(default_factory=list)
    """Per-timestep inlet pressure (Pa)."""
    mass_rate: list[float] = field(default_factory=list)
    """Per-timestep mass flow rate (kg/s)."""
    T_reservoir_initial: list[float] = field(default_factory=list)
    """Per-timestep un-depleted reservoir temperature (K)."""
    P_reservoir: list[float] = field(default_factory=list)
    """Per-timestep un-depleted reservoir pressure (Pa)."""
    rho: list[float] = field(default_factory=list)
    """Per-timestep averaged fluid density (kg/m3)."""
    mu: list[float] = field(default_factory=list)
    """Per-timestep averaged fluid dynamic viscosity (Pa s)."""
    impedance: list[float] = field(default_factory=list)
    """Per-timestep reservoir impedance (Pa s/kg)."""
    delta_p_darcy: list[float] = field(default_factory=list)
    """Per-timestep pressure drop across the reservoir (Pa)."""
    h_inlet: list[float] = field(default_factory=list)
    """Per-timestep inlet specific enthalpy (J/kg)."""
    h_outlet: list[float] = field(default_factory=list)
    """Per-timestep outlet specific enthalpy (J/kg)."""
    cp_fluid: list[float] = field(default_factory=list)
    """Per-timestep fluid heat capacity used for heat transfer (J/(kg·K))."""
    conduction_time_scale: list[float] = field(default_factory=list)
    """Per-timestep β² (s)."""
    dimensionless_half_spacing: list[float] = field(default_factory=list)
    """Per-timestep x_ED (dimensionless)."""
    thermal_drawdown: list[float] = field(default_factory=list)
    """Per-timestep step-averaged drawdown below the initial reservoir temperature (K)."""
    T_outlet: list[float] = field(default_factory=list)
    """Per-timestep step-averaged outlet temperature (K)."""
    P_outlet: list[float] = field(default_factory=list)
    """Per-timestep outlet pressure (Pa)."""
    injection_step_starts: list[tuple[float, ...]] = field(default_factory=list)
    """Per-timestep copy of the step start times the superposition used (s)."""
    injection_temperature_deficits: list[tuple[float, ...]] = field(default_factory=list)
    """Per-timestep copy of the injection-temperature deficits the superposition used (K)."""
    ever_solved: list[bool] = field(default_factory=list)
    """Per-timestep copy of ``state.ever_solved``; always True once recorded."""

    def record(self, state: GringartenReservoirState) -> None:
        """Append one timestep snapshot."""
        self.T_inlet.append(state.T_inlet.get_fresh())
        self.P_inlet.append(state.P_inlet.get_fresh())
        self.mass_rate.append(state.mass_rate.get_fresh())
        self.T_reservoir_initial.append(state.T_reservoir_initial.get_fresh())
        self.P_reservoir.append(state.P_reservoir.get_fresh())
        self.rho.append(state.rho.get_fresh())
        self.mu.append(state.mu.get_fresh())
        self.impedance.append(state.impedance.get_fresh())
        self.delta_p_darcy.append(state.delta_p_darcy.get_fresh())
        self.h_inlet.append(state.h_inlet.get_fresh())
        self.h_outlet.append(state.h_outlet.get_fresh())
        self.cp_fluid.append(state.cp_fluid.get_fresh())
        self.conduction_time_scale.append(state.conduction_time_scale.get_fresh())
        self.dimensionless_half_spacing.append(state.dimensionless_half_spacing.get_fresh())
        self.thermal_drawdown.append(state.thermal_drawdown.get_fresh())
        self.T_outlet.append(state.T_outlet.get_fresh())
        self.P_outlet.append(state.P_outlet.get_fresh())
        self.injection_step_starts.append(state.injection_step_starts.get_fresh())
        self.injection_temperature_deficits.append(state.injection_temperature_deficits.get_fresh())
        self.ever_solved.append(state.ever_solved.get_fresh())


# ---------------------------------------------------------------------------
# Component
# ---------------------------------------------------------------------------


class GringartenReservoir(ReservoirComponent):
    """Fractured (EGS) reservoir: cubic-law fracture flow + Gringarten et al. (1975) heat extraction.

    Implements the DOUBLET well pattern only: the fractures run from the
    injector to the producer, ``well_spacing`` apart. The rock between them
    is impermeable and stores heat as ``common.rock_density`` · ``common.rock_cp``.
    """

    requires_constant_mass_rate: ClassVar[bool] = True
    """The heat model takes β from the current step's mass rate for every
    superposed term, so it holds only for a flow rate that does not change."""

    # ---- YAML configuration fields ----
    common: Common = Field(frozen=True)
    """Shared fluid/rock parameters, the same ``Common`` instance every other
    component in the Workflow holds. See core/specs.py."""
    well_spacing: PositiveFloat = Field(default=707.0, frozen=True)
    """Injector-to-producer horizontal distance (m), from the layout: block;
    also the length L of each fracture in the flow direction."""
    well_pattern: WellPattern | None = Field(frozen=True)
    """Well pattern, threaded from ``Layout.well_pattern``; must be DOUBLET."""
    fracture_height: PositiveFloat = Field(frozen=True)
    """Height H of each fracture, across the flow direction (m)."""
    fracture_aperture: PositiveFloat = Field(frozen=True)
    """Hydraulic aperture w of each fracture (m): the width of the open slot
    that carries the same flow under the cubic law."""
    fracture_count: PositiveInt = Field(frozen=True)
    """Number of identical parallel fractures; they share the mass rate equally."""
    fracture_spacing: PositiveFloat = Field(frozen=True)
    """Distance between adjacent fracture planes (m). Each fracture draws heat
    from the rock up to halfway to its neighbours."""

    # ---- Derived constants (computed once by init(), never touched by solve()) ----
    # Excluded from serialization and not frozen, as in LumpedReservoir: pure
    # functions of the inputs, assigned once by init() through _set_derived.
    wp: WellPattern = Field(default=WellPattern.Doublet, exclude=True)
    """Resolved ``well_pattern``."""
    T_initial: float = Field(default=0.0, exclude=True)
    """Un-depleted reservoir temperature = surface_T + gradient × depth (K)."""
    P_initial: float = Field(default=0.0, exclude=True)
    """Un-depleted reservoir pressure = brine_density × g × reservoir_depth (Pa)."""
    fracture_face_area: float = Field(default=0.0, exclude=True)
    """Area of one face of one fracture, fracture_height × well_spacing (m²)."""
    rock_thermal_effusivity: float = Field(default=0.0, exclude=True)
    """√(k_R · ρ_R · c_R) (J/(m²·K·s^½))."""
    rock_thermal_diffusivity: float = Field(default=0.0, exclude=True)
    """α_R = k_R / (ρ_R · c_R) (m²/s)."""

    # ---- Runtime state / history ----
    state: GringartenReservoirState = Field(default_factory=GringartenReservoirState)
    """Reservoir state of the current solve; an orchestrator that re-solves within a timestep
    restores it first."""
    history: GringartenReservoirHistory = Field(default_factory=GringartenReservoirHistory)
    """Per-timestep record of the reservoir state."""

    def init(self) -> None:
        """Pre-compute the rock's thermal properties and the fracture geometry.

        Raises:
            ConfigError: The well pattern is not DOUBLET.
        """
        wp = self.well_pattern if self.well_pattern is not None else WellPattern.Doublet
        if wp is not WellPattern.Doublet:
            raise ConfigError(
                f"The gringarten reservoir needs layout.well_pattern DOUBLET, not {wp.value}: "
                "its fractures run from one injector to one producer, well_spacing apart.",
            )
        rock_volumetric_heat_capacity = self.common.rock_density * self.common.rock_cp
        self._set_derived(
            wp=wp,
            T_initial=self.common.surface_temperature + self.common.thermal_gradient * self.reservoir_depth,
            P_initial=self.brine_density * self.gravity * self.reservoir_depth,
            fracture_face_area=self.fracture_height * self.well_spacing,
            rock_thermal_effusivity=math.sqrt(self.common.rock_k * rock_volumetric_heat_capacity),
            rock_thermal_diffusivity=self.common.rock_k / rock_volumetric_heat_capacity,
        )

    def _impedance(self, mu: float, rho: float) -> float:
        """Cubic-law impedance of the fractures in parallel, 12 μ L / (ρ N w³ H) (Pa·s/kg)."""
        return (
            12.0
            * mu
            * self.well_spacing
            / (rho * self.fracture_count * self.fracture_aperture**3 * self.fracture_height)
        )

    def fracking_flow_threshold(self, wellbore_diameter: float, mu: float, rho: float) -> float:
        """Mass rate whose cubic-law pressure drop equals ``allowed_over_pressure`` (kg/s).

        ``wellbore_diameter`` does not enter: the flow model has no
        near-wellbore term (see the module docstring).
        """
        del wellbore_diameter
        return self.allowed_over_pressure / self._impedance(mu, rho)

    def cost_items(self, basis: SizingBasis, context: CostContext) -> list[CostItem]:
        """Report no equipment costs: the reservoir is rock, and the wells that reach it are costed as wells.

        Args:
            basis: Unused.
            context: Unused.

        Returns:
            An empty list.
        """
        return []

    def _sizing_quantities(self) -> dict[str, float]:
        """The step's fracture-flow pressure drop (``state.delta_p_darcy``), for the startup pump; it reports no costs."""
        return {FRICTION_LOSS_QUANTITY: self.state.delta_p_darcy.get_fresh()}

    def startup_friction_loss_Pa(self) -> float:
        """The pressure drop across the fractures on the first step (Pa): the reservoir's share of what starts the flow."""
        return self.sizing.first(FRICTION_LOSS_QUANTITY)

    def drilling_quantities(self) -> list[DrillingQuantity]:
        """Report no drilling: the wells that reach the reservoir report their own.

        Returns:
            An empty list.
        """
        return []

    def _heat_capacity_for_transfer(self, T_inj: float, h_in: float, P_in: float) -> float:
        """c_w for the fracture energy balance, as an enthalpy secant from T_inj up to the rock temperature (J/(kg·K)).

        A secant over the temperature range the fluid actually crosses keeps
        the energy balance right for a fluid whose c_p varies strongly with
        temperature, such as CO2 near its critical point. With no temperature
        difference it falls back to c_p at the inlet.
        """
        fluid_name = self.common.fluid_name
        backend = self.common.coolprop_backend
        dT = self.T_initial - T_inj
        if abs(dT) < 1e-6:  # K, below which the secant is 0/0
            return fluid_cp(fluid_name, T_inj, P_in, backend)
        return (fluid_enthalpy(fluid_name, self.T_initial, P_in, backend) - h_in) / dT

    def solve(self, inlet: Stream, step: TimeStep) -> Stream:
        """Compute reservoir outlet (T, P) from cubic-law fracture flow and Gringarten heat extraction."""
        s = self.state

        # Previous-timestep outlet, for the fluid property averages; on the very
        # first solve, the undepleted reservoir state (see LumpedReservoir.solve).
        was_solved_before = s.ever_solved.get_stale()
        s.ever_solved.update(True)
        T_out_prev = self.T_initial if not was_solved_before else s.T_outlet.get_stale()
        P_out_prev = self.P_initial if not was_solved_before else s.P_outlet.get_stale()

        s.h_inlet.update(inlet.h.get_fresh())
        s.P_inlet.update(inlet.P.get_fresh())
        s.mass_rate.update(inlet.mass_rate.get_fresh())
        h_in = s.h_inlet.get_fresh()
        P_in = s.P_inlet.get_fresh()
        mdot = s.mass_rate.get_fresh()

        fluid_name = self.common.fluid_name
        backend = self.common.coolprop_backend
        T_inj = FluidState.with_HP(fluid_name, h_in, P_in, backend).T
        s.T_inlet.update(T_inj)
        s.T_reservoir_initial.update(self.T_initial)
        s.P_reservoir.update(self.P_initial)

        # Pressure: cubic-law flow with fluid properties averaged between inlet and previous outlet.
        rho = 0.5 * (
            fluid_density(fluid_name, T_inj, P_in, backend)
            + fluid_density(fluid_name, T_out_prev, P_out_prev, backend)
        )
        mu = 0.5 * (
            fluid_viscosity(fluid_name, T_inj, P_in, backend)
            + fluid_viscosity(fluid_name, T_out_prev, P_out_prev, backend)
        )
        s.rho.update(rho)
        s.mu.update(mu)
        Z = self._impedance(mu, rho)
        dp = mdot * Z
        s.impedance.update(Z)
        s.delta_p_darcy.update(dp)
        P_out = P_in - dp
        s.P_outlet.update(P_out)

        # Temperature: Gringarten (1975) unit response, superposed over every step's injection temperature.
        cp_w = self._heat_capacity_for_transfer(T_inj, h_in, P_in)
        s.cp_fluid.update(cp_w)
        mass_rate_per_fracture = mdot / self.fracture_count
        beta = 2.0 * self.rock_thermal_effusivity * self.fracture_face_area / (mass_rate_per_fracture * cp_w)
        time_scale = beta**2
        half_spacing = 0.5 * self.fracture_spacing
        x_ed = half_spacing / math.sqrt(self.rock_thermal_diffusivity) / beta
        s.conduction_time_scale.update(time_scale)
        s.dimensionless_half_spacing.update(x_ed)

        starts = (*s.injection_step_starts.get_stale(), step.t_start)
        deficits = (*s.injection_temperature_deficits.get_stale(), self.T_initial - T_inj)
        s.injection_step_starts.update(starts)
        s.injection_temperature_deficits.update(deficits)

        drawdown = self._step_averaged_drawdown(np.array(starts), np.array(deficits), step, time_scale, x_ed)
        s.thermal_drawdown.update(drawdown)

        T_out = self.T_initial - drawdown
        s.T_outlet.update(T_out)
        s.h_outlet.update(fluid_enthalpy(fluid_name, T_out, P_out, backend))

        self.outlet.h.update(s.h_outlet.get_fresh())
        self.outlet.P.update(P_out)
        self.outlet.mass_rate.update(mdot)
        return self.outlet

    @staticmethod
    def _step_averaged_drawdown(
        starts: npt.NDArray[np.float64],
        deficits: npt.NDArray[np.float64],
        step: TimeStep,
        time_scale: float,
        x_ed: float,
    ) -> float:
        """Average of T_R − T_out over ``step``, superposing one unit response per change in the deficit (K).

        Args:
            starts: Start time of every step so far, ``step`` last (s).
            deficits: T_R − T_inj held over each of those steps (K).
            step: The step being solved.
            time_scale: β² (s).
            x_ed: Dimensionless fracture half-spacing.
        """
        jumps = np.diff(deficits, prepend=0.0)
        end = integrated_drawdown((step.t_end - starts) / time_scale, x_ed)
        begin = integrated_drawdown((step.t_start - starts) / time_scale, x_ed)
        return float(jumps @ (end - begin)) * time_scale / step.dt
