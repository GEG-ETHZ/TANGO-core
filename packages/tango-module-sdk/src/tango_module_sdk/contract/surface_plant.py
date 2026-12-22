# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The surface-plant contract: what any plant at the surface exchanges with TANGO, in SI units.

A plant module (RevORC's reversible ORC / heat pump, TANGO's own TESPy plant, or another one)
evaluates one *unit* of the plant, as the module defines it (RevORC: one nominal module). TANGO
sends a batch of operating points (the representative hours of a step, for example) and reads
back one result per point; it splits its brine flow between units, adds their results up and
weights the hours, so none of that is in the contract. The model keeps nothing between calls
(``TrialMode.STATELESS``).

TANGO asks for a mode per point: electricity (``power``), heat (``heat``) or nothing (``off``).
When a session opens, the module names the modes it supports, the inputs each mode needs, and
the ranges it is valid in; TANGO checks against those before it sends anything. Every quantity
is SI; the module converts to its own units.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, model_validator

from tango_module_sdk.contract.envelope import (
    MESSAGE_CONFIG,
    ContractSpec,
    ContractVersion,
    EvaluateRequest,
    EvaluateResponse,
    SessionCreated,
    TemplateName,
    TrialMode,
)


class PlantMode(StrEnum):
    """What TANGO asks a plant unit to do at one operating point."""

    POWER = "power"
    """Generate electricity from the brine's heat (an ORC, a flash plant)."""
    HEAT = "heat"
    """Deliver heat to a heat sink (a heat pump, a heat exchanger)."""
    OFF = "off"
    """Run neither; the unit takes no brine."""


class PlantSetup(BaseModel):
    """What TANGO tells a plant module when a session opens."""

    model_config = MESSAGE_CONFIG

    template: TemplateName
    """The module's template, a file in its template folder; TANGO names it, the module reads it."""
    fluid: str = Field(min_length=1)
    """The brine, by TANGO's fluid name (``common.fluid_name``), for example ``"H2O"``."""


class PlantInput(StrEnum):
    """An input of an operating point, by its ``OperatingPoint`` field: what a module's settings name.

    Every field of ``OperatingPoint`` but ``mode`` is one, so a module names an input by type
    and a misspelled name is refused where it enters.
    """

    BRINE_INLET_TEMPERATURE = "brine_inlet_temperature"
    BRINE_INLET_PRESSURE = "brine_inlet_pressure"
    BRINE_AVAILABLE_MASS_RATE = "brine_available_mass_rate"
    BRINE_MIN_OUTLET_TEMPERATURE = "brine_min_outlet_temperature"
    AMBIENT_TEMPERATURE = "ambient_temperature"
    HEAT_DEMAND = "heat_demand"
    SINK_SUPPLY_TEMPERATURE = "sink_supply_temperature"
    SINK_RETURN_TEMPERATURE = "sink_return_temperature"


class InputRange(BaseModel):
    """The range of one input within which a module's results are valid; endpoints included."""

    model_config = MESSAGE_CONFIG

    input: PlantInput
    """The input the range bounds."""
    minimum: float
    """Lower end, in the input's SI unit."""
    maximum: float
    """Upper end, in the input's SI unit."""


class PlantSettings(BaseModel):
    """What a plant module reports when a session opens: what it is, what it needs, where it is valid."""

    model_config = MESSAGE_CONFIG

    model: str
    """The model, for example ``"RevORCHP-SM"``."""
    model_version: str
    """Its version, as installed on the server."""
    unit: str
    """What one unit of the plant is, in words, for example one nominal module of a given size."""
    modes: list[PlantMode]
    """The modes the module supports; ``off`` is always among them."""
    required_inputs: dict[PlantMode, list[PlantInput]]
    """For each supported mode, the inputs a point in that mode must give."""
    validity: dict[PlantMode, list[InputRange]]
    """For each supported mode, the declared range of each bounded input, in SI units."""


class OperatingPoint(BaseModel):
    """One operating point of one plant unit; a field a mode does not need stays ``None``."""

    model_config = MESSAGE_CONFIG

    mode: PlantMode
    """What the unit is asked to do."""
    brine_inlet_temperature: float | None = Field(default=None, gt=0)
    """Temperature of the brine reaching the unit (K)."""
    brine_inlet_pressure: float | None = Field(default=None, gt=0)
    """Absolute pressure of the brine reaching the unit (Pa)."""
    brine_available_mass_rate: float | None = Field(default=None, ge=0)
    """Brine flow available to this unit (kg/s); the unit may use less."""
    brine_min_outlet_temperature: float | None = Field(default=None, gt=0)
    """Lowest temperature the brine may leave the unit at (K), for example to avoid scaling."""
    ambient_temperature: float | None = Field(default=None, gt=0)
    """Ambient air temperature, the heat rejection's limit (K)."""
    heat_demand: float | None = Field(default=None, ge=0)
    """Heat the sink asks for (W); in other modes optional, to track the heat left unmet."""
    sink_supply_temperature: float | None = Field(default=None, gt=0)
    """Temperature at which the heat sink is supplied (K)."""
    sink_return_temperature: float | None = Field(default=None, gt=0)
    """Temperature at which the heat sink returns (K), below the supply temperature."""

    @model_validator(mode="after")
    def check_sink(self) -> Self:
        """Refuse a sink that returns warmer than it is supplied."""
        supply, back = self.sink_supply_temperature, self.sink_return_temperature
        if supply is not None and back is not None and back >= supply:
            raise ValueError(
                f"sink_return_temperature ({back!r} K) must be below sink_supply_temperature ({supply!r} K).",
            )
        return self


class OperatingPoints(BaseModel):
    """A batch of operating points, evaluated in order: the inputs of one evaluation."""

    model_config = MESSAGE_CONFIG

    points: list[OperatingPoint]
    """The points, for example the representative hours of one step."""


class PointResult(BaseModel):
    """What one plant unit does at one operating point."""

    model_config = MESSAGE_CONFIG

    mode: PlantMode
    """The mode the point asked for."""
    net_electric_power: float
    """Net electric power (W): positive when the unit exports, negative when it consumes (a heat pump)."""
    delivered_heat: float = Field(ge=0)
    """Heat delivered to the sink (W)."""
    unmet_heat: float | None = Field(ge=0)
    """Heat demand left unmet (W); ``None`` when the point gave no demand."""
    brine_outlet_temperature: float | None = Field(gt=0)
    """Temperature of the brine leaving the unit (K); ``None`` when the unit did not run."""
    brine_used_mass_rate: float = Field(ge=0)
    """Brine flow the unit used (kg/s)."""
    operating_status: str
    """How the unit ran, in the module's words, for example ``"active"``, ``"partial_delivery"`` or ``"off"``."""
    within_validity: bool | None
    """Whether the inputs lie in the module's declared ranges; ``None`` when nothing was evaluated."""
    extrapolated: bool | None
    """Whether the model extrapolated beyond what it was fitted on; ``None`` when nothing was evaluated."""
    violations: list[str]
    """Each input outside a range, in the module's words."""
    warnings: list[str]
    """The model's own warnings, as it words them; TANGO records them without judging them."""
    flags: dict[str, bool | None]
    """The module's own status flags, by its names; their meaning is the module's."""


class PlantResults(BaseModel):
    """One result per operating point, in the order of the points: the answer to one evaluation."""

    model_config = MESSAGE_CONFIG

    points: list[PointResult]
    """The results."""


SURFACE_PLANT = ContractSpec(
    name="surface-plant",
    version=ContractVersion(major=1, minor=0),
    trial_mode=TrialMode.STATELESS,
    setup=PlantSetup,
    settings=PlantSettings,
    inputs=OperatingPoints,
    result=PlantResults,
)
"""A plant at the surface, evaluated at batches of operating points, keeping nothing between calls."""


class PlantSessionCreated(SessionCreated[PlantSettings]):
    """A new session and the plant module's settings."""


class PlantEvaluateRequest(EvaluateRequest[OperatingPoints]):
    """One evaluation of a batch of operating points."""


class PlantEvaluateResponse(EvaluateResponse[PlantResults]):
    """The results of one evaluation."""
