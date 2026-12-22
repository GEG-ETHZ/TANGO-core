# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The subsurface-loop contract: what TANGO and a loop model exchange, in the model's terms.

A loop model (RAFT today) is told the loop's geometry, reports its own settings, and runs trials
from its committed state, then commits one (``TrialMode.REPEATABLE``). TANGO sends the mass rate
and temperature at the injection wellhead and the pressure at the production wellhead; the model
returns the pressure, temperature and mass rate at both wellheads.

Every message is a frozen pydantic model in SI units that rejects non-finite numbers, so a value
cannot change or turn into NaN between the model and TANGO's checks, and the same messages
validate a model in TANGO's process and over the REST API. Enthalpy never appears: TANGO
converts between enthalpy and temperature with its own fluid properties. TANGO's checks of what
a model reports are TANGO's own (``tango_core.external.loop_checks``).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from tango_module_sdk.contract.envelope import (
    MESSAGE_CONFIG,
    ContractSpec,
    ContractVersion,
    SessionCreated,
    TemplateName,
    TrialMode,
    TrialRequest,
    TrialResponse,
)


class WellheadCondition(StrEnum):
    """A quantity a loop model holds fixed at a wellhead, as TANGO tells it to."""

    MASS_RATE = "mass_rate"
    TEMPERATURE = "temperature"
    PRESSURE = "pressure"


REQUIRED_INJECTION_CONDITIONS = frozenset({WellheadCondition.MASS_RATE, WellheadCondition.TEMPERATURE})
"""What the coupling fixes at the injection wellhead: TANGO sets the mass rate and injection temperature."""
REQUIRED_PRODUCTION_CONDITIONS = frozenset({WellheadCondition.PRESSURE})
"""What the coupling fixes at the production wellhead: the pressure the surface plant needs."""


class LoopGeometry(BaseModel):
    """The loop TANGO describes to the model: three well segments with one diameter and roughness."""

    model_config = MESSAGE_CONFIG

    injection_length: float = Field(gt=0)
    """Length of the vertical injection well (m)."""
    horizontal_length: float = Field(gt=0)
    """Length of the horizontal well (m)."""
    production_length: float = Field(gt=0)
    """Length of the vertical production well (m)."""
    diameter: float = Field(gt=0)
    """Inner diameter (m), the same along the whole loop."""
    pipe_roughness: float = Field(gt=0)
    """Absolute wall roughness (m), the same along the whole loop."""

    @property
    def segment_lengths(self) -> tuple[float, float, float]:
        """The three segment lengths (m), in flow order."""
        return (self.injection_length, self.horizontal_length, self.production_length)


class LoopSetup(BaseModel):
    """What TANGO tells a loop model when a session opens: the template to run, and the loop's geometry."""

    model_config = MESSAGE_CONFIG

    template: TemplateName
    """The module's template, a file in its template folder (RAFT: its config template, which
    names its mesh); TANGO names it, the module reads it."""
    geometry: LoopGeometry
    """The loop TANGO simulates; the model checks its template against it."""


class SiteSetting(StrEnum):
    """A setting of the site a loop model reports (a ``LoopSettings`` field), which TANGO compares with its config."""

    FLUID = "fluid"
    ROCK_DENSITY = "rock_density"
    ROCK_SPECIFIC_HEAT = "rock_specific_heat"
    ROCK_THERMAL_CONDUCTIVITY = "rock_thermal_conductivity"
    SURFACE_TEMPERATURE = "surface_temperature"
    THERMAL_GRADIENT = "thermal_gradient"


class LoopSettings(BaseModel):
    """What a loop model reports about its own setup, for TANGO to compare with its config.

    The last three fields say how TANGO is to check the model: how closely it conserves mass,
    whether it represents liquid only, and where in its own config each site setting comes from.
    """

    model_config = MESSAGE_CONFIG

    fluid: str
    """The fluid, by TANGO's name (``common.fluid_name``)."""
    rock_density: float
    """Rock density (kg/m3)."""
    rock_specific_heat: float
    """Rock specific heat capacity (J/(kg K))."""
    rock_thermal_conductivity: float
    """Rock thermal conductivity (W/(m K))."""
    surface_temperature: float
    """Undisturbed temperature at the surface (K), the top of the initial temperature profile."""
    thermal_gradient: float
    """Geothermal gradient of the initial temperature profile (K/m)."""
    segment_lengths: tuple[float, float, float]
    """Lengths (m) of the injection, horizontal and production segments the model is built for."""
    injection_wellhead_conditions: frozenset[WellheadCondition]
    """What the model holds fixed at the injection wellhead."""
    production_wellhead_conditions: frozenset[WellheadCondition]
    """What the model holds fixed at the production wellhead."""
    mass_rate_rel_tol: float = Field(gt=0, lt=1)
    """How closely the model's solver conserves mass: TANGO accepts the mass rate the model returns
    at either wellhead within this relative tolerance of the loop's, and refuses the trial otherwise."""
    liquid_only: bool = False
    """The model represents compressed liquid only: TANGO refuses an outlet at or above saturation,
    or above the critical temperature, as a ``SaturationError``."""
    setting_sources: dict[SiteSetting, str] = Field(default_factory=dict)
    """Where in the model's own config each site setting comes from (RAFT: ``rock_density`` is
    ``material.solid.density``), so a mismatch names the key to change; a setting left out is
    named as itself."""


class InjectionWellheadInputs(BaseModel):
    """What TANGO fixes at the injection wellhead for one trial."""

    model_config = MESSAGE_CONFIG

    mass_rate: float
    """Mass rate into the loop (kg/s)."""
    temperature: float = Field(gt=0)
    """Temperature of the injected fluid (K)."""


class ProductionWellheadInputs(BaseModel):
    """What TANGO fixes at the production wellhead for one trial."""

    model_config = MESSAGE_CONFIG

    pressure: float = Field(gt=0)
    """Pressure the loop delivers at the production wellhead (Pa)."""


class LoopTrialInputs(BaseModel):
    """The inputs of one trial."""

    model_config = MESSAGE_CONFIG

    injection_wellhead: InjectionWellheadInputs
    """What TANGO fixes where the fluid enters the loop."""
    production_wellhead: ProductionWellheadInputs
    """What TANGO fixes where the fluid leaves the loop."""


class WellheadValues(BaseModel):
    """The state of the fluid at one wellhead at the end of a trial."""

    model_config = MESSAGE_CONFIG

    pressure: float = Field(gt=0)
    """Pressure (Pa)."""
    temperature: float = Field(gt=0)
    """Temperature (K)."""
    mass_rate: float
    """Mass rate along the flow (kg/s): into the loop at the injection wellhead, out at the production one."""


class LoopTrialResult(BaseModel):
    """The result of one trial."""

    model_config = MESSAGE_CONFIG

    injection_wellhead: WellheadValues
    """The fluid entering the loop; its pressure is the injection pressure the surface plant delivers."""
    production_wellhead: WellheadValues
    """The fluid leaving the loop."""


class LoopWellProfile(BaseModel):
    """The fluid along the well at the end of a trial, node by node from the injection to the production wellhead.

    TANGO draws the subsurface part of its phase diagrams from it, with its own fluid properties.
    """

    model_config = MESSAGE_CONFIG

    distance: tuple[float, ...] = Field(min_length=2)
    """Distance (m) along the well of each node, from the injection wellhead."""
    pressure: tuple[float, ...] = Field(min_length=2)
    """Pressure (Pa) at each node."""
    temperature: tuple[float, ...] = Field(min_length=2)
    """Temperature (K) at each node."""

    @model_validator(mode="after")
    def check_one_value_per_node(self) -> Self:
        """Raise unless distance, pressure and temperature are given at the same nodes."""
        if not len(self.distance) == len(self.pressure) == len(self.temperature):
            raise ValueError(
                f"A well profile needs one value per node: {len(self.distance)} distances, "
                f"{len(self.pressure)} pressures, {len(self.temperature)} temperatures.",
            )
        return self


class ModelStatistic(BaseModel):
    """One number a loop model reports about a trial, such as how many internal timesteps it took."""

    model_config = MESSAGE_CONFIG

    value: float
    """The number."""
    unit: str = Field(min_length=1)
    """Its unit, as TANGO writes it in a CSV column header: ``"-"`` for a count, ``"s"`` for seconds."""


STATISTIC_NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_]*$"
"""A statistic's name: letters, digits and underscores, so TANGO can name a CSV column after it."""
StatisticName = Annotated[str, StringConstraints(pattern=STATISTIC_NAME_PATTERN)]


class LoopTrialDiagnostics(BaseModel):
    """What a loop model reports about one trial beyond its result; both parts are optional."""

    model_config = MESSAGE_CONFIG

    well_profile: LoopWellProfile | None = None
    """The fluid along the well; ``None`` if the model has no profile. TANGO then draws the loop
    in the phase diagram as one line from its inlet to its outlet, and cannot size the startup
    pump, which needs the loop's friction along the well."""
    statistics: dict[StatisticName, ModelStatistic] = Field(default_factory=dict)
    """The model's own numbers about the trial, by the model's own names (RAFT: its timestep
    statistics); TANGO records and exports them as given."""


SUBSURFACE_LOOP = ContractSpec(
    name="subsurface-loop",
    version=ContractVersion(major=1, minor=0),
    trial_mode=TrialMode.REPEATABLE,
    setup=LoopSetup,
    settings=LoopSettings,
    inputs=LoopTrialInputs,
    result=LoopTrialResult,
)
"""A loop of wells through the rock, as RAFT models it: trials from the committed state, then a commit."""


class LoopSessionCreated(SessionCreated[LoopSettings]):
    """A new session and the loop model's effective settings."""


class LoopTrialRequest(TrialRequest[LoopTrialInputs]):
    """One trial of the loop from the committed state."""


class LoopTrialResponse(TrialResponse[LoopTrialResult]):
    """The loop's result of one trial."""
