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

from pydantic import BaseModel, Field

from tango_module_sdk.contract.envelope import (
    MESSAGE_CONFIG,
    ContractSpec,
    SessionCreated,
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


class LoopSettings(BaseModel):
    """What a loop model reports about its own setup, for TANGO to compare with its config."""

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


SUBSURFACE_LOOP = ContractSpec(
    name="subsurface-loop",
    version="1",
    trial_mode=TrialMode.REPEATABLE,
    setup=LoopGeometry,
    settings=LoopSettings,
    inputs=LoopTrialInputs,
    result=LoopTrialResult,
)
"""A loop of wells through the rock, as RAFT models it: trials from the committed state, then a commit."""

LoopSessionCreated = SessionCreated[LoopSettings]
"""A new session and the loop model's effective settings."""
LoopTrialRequest = TrialRequest[LoopTrialInputs]
"""One trial of the loop from the committed state."""
LoopTrialResponse = TrialResponse[LoopTrialResult]
"""The loop's result of one trial."""
