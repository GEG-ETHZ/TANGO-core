# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The subsurface loop's messages: frozen, finite, and described by a JSON Schema that names units."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from tango_module_sdk.contract.subsurface_loop import (
    InjectionWellheadInputs,
    LoopTrialInputs,
    LoopTrialResult,
    WellheadValues,
)


def test_a_non_finite_value_is_rejected_when_a_message_is_built() -> None:
    """NaN or infinity never reaches TANGO as a value from a model, nor reaches a model from TANGO."""
    with pytest.raises(ValidationError):
        WellheadValues(pressure=7.0e6, temperature=math.nan, mass_rate=30.0)
    with pytest.raises(ValidationError):
        InjectionWellheadInputs(mass_rate=math.inf, temperature=323.15)


def test_a_message_cannot_change_after_it_is_built() -> None:
    """Messages are frozen, so a value cannot be altered between the model and the check."""
    values = WellheadValues(pressure=7.0e6, temperature=400.0, mass_rate=30.0)
    with pytest.raises(ValidationError):
        values.pressure = 1.0


def test_the_trial_inputs_schema_names_both_wellheads_with_units() -> None:
    """The JSON Schema a REST API would publish lists the inputs at each wellhead, with their units."""
    schema = LoopTrialInputs.model_json_schema()
    assert set(schema["properties"]) == {"injection_wellhead", "production_wellhead"}
    injection = schema["$defs"]["InjectionWellheadInputs"]["properties"]
    production = schema["$defs"]["ProductionWellheadInputs"]["properties"]
    assert set(injection) == {"mass_rate", "temperature"}
    assert set(production) == {"pressure"}
    assert "(kg/s)" in injection["mass_rate"]["description"]
    assert "(K)" in injection["temperature"]["description"]
    assert "(Pa)" in production["pressure"]["description"]


def test_the_trial_result_schema_reports_pressure_temperature_and_mass_rate_at_both_wellheads() -> None:
    """A trial's result names the same two wellheads, each with pressure, temperature and mass rate."""
    schema = LoopTrialResult.model_json_schema()
    assert set(schema["properties"]) == {"injection_wellhead", "production_wellhead"}
    assert set(schema["$defs"]["WellheadValues"]["properties"]) == {"pressure", "temperature", "mass_rate"}
