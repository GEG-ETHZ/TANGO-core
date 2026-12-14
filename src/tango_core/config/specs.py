# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Spec classes: what a person writes about a component, and nothing else.

A spec holds a component's config fields, each with its type and bounds,
its unit and its default, and the component's ports. It loads no solver,
so a program can describe, check and store a circuit cheaply.

The component class that runs inherits its fields from its spec and adds
the physics and the state. For example ``LumpedReservoir`` inherits
``LumpedReservoirSpec``, so ``reservoir_depth`` is declared once, here.

Three kinds of field are left out of a spec on purpose, and stay on the
component classes:

- the wiring (``component_idx``, ``prev``, ``next``), which a circuit's
  connections replace;
- the settings the workflow threads into every component (``common``,
  ``well_spacing``, ``well_pattern``, ``target_extraction_pressure``);
- ``save_interval`` and every runtime or computed field.

Every field has a default, so ``Spec()`` is valid. A default that depends
on the site is marked ``review`` and reported by ``Circuit.validate()``
while it is in use. A value that TANGO-core fills in when it is left out
(see ``tango_core.config.linked_quantities``) is ``None`` by default and
marked ``derived``.

Example:
    >>> from tango_core.config import LumpedReservoirSpec
    >>> LumpedReservoirSpec(reservoir_depth=4200.0).reservoir_depth
    4200.0
"""

from __future__ import annotations

import enum
from typing import Annotated, Any, ClassVar

from annotated_types import Gt, Lt
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt

from tango_core.core.constants import GRAVITY
from tango_core.core.physics_model_choices import FrictionModel, HeatTransferModel


class PortKind(enum.StrEnum):
    """Where a port sits: an outlet may feed an inlet when their kinds overlap."""

    WELLHEAD = "wellhead"
    """At the surface, where a well meets the plant."""
    DOWNHOLE = "downhole"
    """Below ground: at the reservoir, or where two well segments meet."""


def spec_field(
    default: Any = None,
    *,
    unit: str | None,
    review: bool = False,
    derived: bool = False,
    frozen: bool = True,
    default_factory: Any = None,
) -> Any:
    """A spec field with its unit and markers as data.

    The field's description is its attribute docstring (``ComponentSpec``
    sets ``use_attribute_docstrings``), and its bounds come from its type.

    Args:
        default: The default value; ``None`` for a derived field.
        unit: The unit, or ``None`` for a value without one.
        review: The default depends on the site; ``Circuit.validate()``
            warns while it is in use.
        derived: TANGO-core fills the value in when it is left out.
        frozen: The value cannot be assigned after construction.
        default_factory: Makes a fresh default, for a mutable one.

    Returns:
        A pydantic ``FieldInfo``.
    """
    extra: dict[str, Any] = {"unit": unit, "review": review, "derived": derived}
    if default_factory is not None:
        return Field(default_factory=default_factory, frozen=frozen, json_schema_extra=extra)
    return Field(default=default, frozen=frozen, json_schema_extra=extra)


class ComponentSpec(BaseModel):
    """Base of every spec: a component's config fields and its ports.

    Fields are frozen one by one rather than through the model config,
    because the component classes that inherit them carry mutable state.
    """

    model_config = ConfigDict(extra="forbid", use_attribute_docstrings=True)

    TYPE: ClassVar[str]
    """The ``type`` key of the component in a config."""
    VARIANT: ClassVar[str]
    """The ``variant`` key of the component in a config."""
    PORTS: ClassVar[dict[str, frozenset[PortKind]]] = {}
    """Ports by name: ``in*`` are inlets, ``out*`` outlets."""
    NEEDED_TO_RUN: ClassVar[frozenset[str]] = frozenset()
    """Derived fields a run cannot do without: when the circuit cannot derive
    one, ``Circuit.validate()`` reports it."""


# ---------------------------------------------------------------------------
# Wells
# ---------------------------------------------------------------------------


class WellSpec(ComponentSpec):
    """The geometry every well has."""

    NEEDED_TO_RUN: ClassVar[frozenset[str]] = frozenset({"well_length"})

    well_length: PositiveFloat | None = spec_field(unit="m", derived=True)
    """Total wellbore length from wellhead to bottom (m)."""
    diameter: PositiveFloat = spec_field(0.4, unit="m")
    """Wellbore inner diameter (m)."""
    pipe_roughness: PositiveFloat = spec_field(55e-6, unit="m")
    """Absolute pipe wall roughness for Darcy-Weisbach friction (m)."""
    gravity: PositiveFloat = spec_field(GRAVITY, unit="m/s2")
    """Gravitational acceleration (m/s²) — defaults to core/constants.py's
    GRAVITY, overridable per well since gravity varies regionally."""


class NumericalWellSpec(WellSpec):
    """A well that is marched cell by cell (``NumericalWell``)."""

    angle_from_vert_deg: float = spec_field(0.0, unit="deg")
    """0 = straight down (injection), 180 = straight up (production), 90 =
    horizontal. Values in between describe a deviated well."""
    num_cells: PositiveInt | None = spec_field(unit=None, derived=True)
    """Axial discretization cell count. ``well_length``, ``num_cells`` and
    ``cell_length`` are linked (``well_length = num_cells * cell_length``);
    a config may give ``num_cells``, ``cell_length``, both (they must agree)
    or neither (``num_cells`` then defaults to ``TARGET_CELL_LENGTH_M`` per
    cell, rounded up to the nearest 10 -- see that constant's docstring).
    Resolved by ``NumericalWell``'s ``_resolve_discretization`` validator. To change
    ``well_length`` in a config dict, use ``set_well_length``, which makes
    the caller choose which of the other two absorbs the change."""
    cell_length: PositiveFloat | None = spec_field(unit="m", derived=True)
    """Flow-path length per cell (m), exactly ``well_length / num_cells``.
    Given alone in a config, it is a target: ``num_cells`` becomes the
    smallest count whose cells are no longer than it, and this field is
    then set to the exact resulting length. Used for friction and heat-loss
    geometry, deliberately *not* scaled by angle, since those depend on
    distance traveled."""
    wellhead_depth: float | None = spec_field(unit="m", derived=True)
    """True vertical depth (m) of the well's shallow end, whichever way the
    fluid flows: the top of an injection or production well (0 for a well
    that reaches the surface; the bottom of the upper segment for the lower
    segment of a split production well), or the depth of a horizontal well.
    The rock temperature at each cell (``T_r``) is measured from here.
    Left out, it is derived where the circuit links it (the lower segment of
    a split production well) and 0 otherwise."""
    gravity_scale_factor: float = spec_field(1.0, unit=None)
    """Multiplier on ``gravity`` in the march's pressure and enthalpy steps (dimensionless); 1.0 is
    real gravity."""
    friction_model: FrictionModel = spec_field(FrictionModel.HAALAND, unit=None)
    """Friction-factor correlation for the pressure loss."""
    heat_transfer_model: HeatTransferModel = spec_field(HeatTransferModel.ZHANG_2011, unit=None)
    """Correlation for heat exchange between the fluid and the surrounding rock."""


class NumericalInjectionWellSpec(NumericalWellSpec):
    """A numerical injection well: from the plant at the wellhead down to the reservoir."""

    TYPE: ClassVar[str] = "injection_well"
    VARIANT: ClassVar[str] = "numerical"
    PORTS: ClassVar[dict[str, frozenset[PortKind]]] = {
        "in1": frozenset({PortKind.WELLHEAD}),
        "out1": frozenset({PortKind.DOWNHOLE}),
    }


class NumericalProductionWellSpec(NumericalWellSpec):
    """A numerical production well, or one segment of a split one.

    Its outlet is at the wellhead or downhole: a lower segment ends where
    the upper one starts, below ground.
    """

    TYPE: ClassVar[str] = "production_well"
    VARIANT: ClassVar[str] = "numerical"
    PORTS: ClassVar[dict[str, frozenset[PortKind]]] = {
        "in1": frozenset({PortKind.DOWNHOLE}),
        "out1": frozenset({PortKind.WELLHEAD, PortKind.DOWNHOLE}),
    }

    angle_from_vert_deg: float = spec_field(180.0, unit="deg")
    """Well angle from vertical (degrees); 180, straight up, for production."""


class NumericalProductionWellWithPumpSpec(NumericalProductionWellSpec):
    """The upper segment of a split production well, with a downhole pump."""

    TYPE: ClassVar[str] = "production_well_with_pump"

    pump_efficiency: Annotated[float, Gt(0.0), Lt(1.0)] = spec_field(0.55, unit=None)
    """Pump efficiency (dimensionless): the isentropic enthalpy rise divided by
    the actual one, which is also the electricity drawn per unit mass. Strictly
    between 0 and 1. Defaults to **0.55**, the overall
    electric submersible pump (ESP) string efficiency of van 't Spijker &
    Ungemach (2016) (see ``docs/SOURCES.md#vantspijker2016``): pump 70% ×
    motor 90% × cable 97% × transformer 99% × frequency converter 94%. The
    overall figure is used, not the 70% pump-only one, because downhole pump
    power is billed as electricity drawn at the surface. See the class's
    Assumptions section for what this means for the fluid's enthalpy, and
    ``solve()``'s docstring for the pump model this scales."""


# ---------------------------------------------------------------------------
# Reservoir
# ---------------------------------------------------------------------------


class ReservoirSpec(ComponentSpec):
    """What every reservoir has."""

    NEEDED_TO_RUN: ClassVar[frozenset[str]] = frozenset({"hydro_static_pressure"})

    reservoir_depth: PositiveFloat = spec_field(5000.0, unit="m", review=True)
    """Depth of the reservoir mid-point (m)."""
    thickness: PositiveFloat = spec_field(300.0, unit="m", review=True)
    """Reservoir thickness (m)."""
    permeability: PositiveFloat = spec_field(5.0e-14, unit="m2", review=True)
    """Reservoir permeability (m²)."""
    porosity: PositiveFloat = spec_field(0.1, unit=None, review=True)
    """Reservoir porosity (dimensionless)."""
    hydro_static_pressure: PositiveFloat | None = spec_field(unit="Pa", derived=True)
    """Hydrostatic pressure at reservoir depth (Pa), used only for the
    fracking-safety ceiling. Derived from the config as ``brine_density ×
    gravity × reservoir_depth`` (see ``tango_core.config.linked_quantities``),
    so it's the same pressure the reservoir starts at; a config value that
    disagrees raises ``ConfigError``. For another in-situ density, set
    ``brine_density`` and leave this out."""
    over_pressure_percentage: PositiveFloat = spec_field(10.0, unit="%", review=True)
    """Over-pressure as a percentage of hydrostatic pressure (%). Combines
    with ``hydro_static_pressure`` for the fracking-safety ceiling only."""
    brine_density: PositiveFloat = spec_field(1000.0, unit="kg/m3")
    """Brine density (kg/m³). Sets both the reservoir's initial/undepleted
    pressure and ``hydro_static_pressure``, each ``brine_density × g ×
    reservoir_depth``."""
    gravity: PositiveFloat = spec_field(GRAVITY, unit="m/s2")
    """Gravitational acceleration (m/s²) — defaults to core/constants.py's
    GRAVITY, overridable per reservoir since gravity varies regionally."""


class LumpedReservoirSpec(ReservoirSpec):
    """A 0-D reservoir: doublet radial-flow impedance and thermal depletion."""

    TYPE: ClassVar[str] = "reservoir"
    VARIANT: ClassVar[str] = "lumped"
    PORTS: ClassVar[dict[str, frozenset[PortKind]]] = {
        "in1": frozenset({PortKind.DOWNHOLE}),
        "out1": frozenset({PortKind.DOWNHOLE}),
    }

    well_eff_diameter: PositiveFloat | None = spec_field(unit="m", derived=True)
    """Effective well diameter for the impedance calculation (m): the mean
    of the injection and production well diameters. Derived from the config
    (see ``tango_core.config.linked_quantities``); a config value that
    disagrees raises ``ConfigError``.
    """
    net_to_gross_ratio: float = spec_field(1.0, unit=None)
    """Net-to-gross ratio for effective reservoir thickness (dimensionless)."""


# ---------------------------------------------------------------------------
# Surface
# ---------------------------------------------------------------------------


class SurfaceSpec(ComponentSpec):
    """What every surface plant has."""

    injection_pressure: PositiveFloat = spec_field(3.16e6, unit="Pa", review=True, frozen=False)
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
    pipe_diameter: PositiveFloat = spec_field(0.201, unit="m")
    """Surface pipe inner diameter (m)."""
    pipe_roughness: PositiveFloat = spec_field(55e-6, unit="m")
    """Absolute pipe wall roughness (m)."""
    approach_temperature: PositiveFloat = spec_field(7.0, unit="K")
    """Heat exchanger approach temperature (K).

    Residual gap between the cooled fluid's final temperature and the ambient
    temperature into which heat is being rejected.
    """


class GraphSurfaceSpec(SurfaceSpec):
    """A TESPy plant whose topology is read from the ``power_plant`` block."""

    TYPE: ClassVar[str] = "surface"
    VARIANT: ClassVar[str] = "graph"
    PORTS: ClassVar[dict[str, frozenset[PortKind]]] = {
        "in1": frozenset({PortKind.WELLHEAD}),
        "out1": frozenset({PortKind.WELLHEAD}),
    }

    power_plant: dict[str, Any] = spec_field(unit=None, default_factory=dict)
    """``{"nodes": {name: {type, role?, ...attrs}}, "edges": {n: {source, target,
    source_port?, target_port?}}}``. See module docstring for the full shape.
    """
    record_node_detail: bool = spec_field(True, unit=None)
    """If True (default), populate state.node_detail / history.node_history
    with every node's P/Q/T/p/m each solve(). Set False to skip this
    (e.g. a large network run over many timesteps where the extra
    bookkeeping/storage isn't worth it)."""


SPEC_CLASSES: dict[tuple[str, str], type[ComponentSpec]] = {
    (spec.TYPE, spec.VARIANT): spec
    for spec in (
        NumericalInjectionWellSpec,
        LumpedReservoirSpec,
        NumericalProductionWellSpec,
        NumericalProductionWellWithPumpSpec,
        GraphSurfaceSpec,
    )
}
"""Every spec a circuit can hold, by ``(type, variant)``."""
