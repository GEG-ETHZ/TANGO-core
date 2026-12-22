# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The subsurface loop's messages: frozen, finite, and described by a JSON Schema that names units."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from tango_module_sdk.contract.subsurface_loop import (
    InjectionWellheadInputs,
    LoopSettings,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialResult,
    LoopWellProfile,
    ModelStatistic,
    SiteSetting,
    WellheadCondition,
    WellheadValues,
)

EXAMPLE_SETTINGS: dict[str, object] = {
    "fluid": "H2O",
    "rock_density": 2650.0,
    "rock_specific_heat": 1000.0,
    "rock_thermal_conductivity": 3.0,
    "surface_temperature": 288.15,
    "thermal_gradient": 0.03,
    "segment_lengths": (2000.0, 3000.0, 2000.0),
    "injection_wellhead_conditions": frozenset({WellheadCondition.MASS_RATE, WellheadCondition.TEMPERATURE}),
    "production_wellhead_conditions": frozenset({WellheadCondition.PRESSURE}),
}
"""What a loop model reports about a site, without how TANGO is to check it."""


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


def a_profile(nodes: int = 3) -> LoopWellProfile:
    """Return a profile with ``nodes`` nodes, 100 m apart, warming from 320 K and losing pressure."""
    return LoopWellProfile(
        distance=tuple(100.0 * i for i in range(nodes)),
        pressure=tuple(7.0e6 - 1.0e5 * i for i in range(nodes)),
        temperature=tuple(320.0 + 10.0 * i for i in range(nodes)),
    )


def test_a_model_without_a_profile_or_statistics_reports_empty_diagnostics() -> None:
    """Both parts are optional, so any loop model can answer for its diagnostics."""
    diagnostics = LoopTrialDiagnostics()

    assert diagnostics.well_profile is None
    assert diagnostics.statistics == {}


def test_a_well_profile_holds_one_value_of_each_quantity_per_node() -> None:
    """Distance, pressure and temperature are given at the same nodes."""
    assert len(a_profile(nodes=4).pressure) == 4
    with pytest.raises(ValidationError, match="one value per node"):
        LoopWellProfile(
            distance=(0.0, 100.0, 200.0),
            pressure=(7.0e6, 6.9e6),
            temperature=(320.0, 330.0, 340.0),
        )


def test_a_well_profile_has_at_least_two_nodes() -> None:
    """A profile along the well joins the injection wellhead to the production wellhead."""
    with pytest.raises(ValidationError):
        a_profile(nodes=1)


def test_a_statistic_carries_its_unit_and_a_name_that_fits_a_column() -> None:
    """TANGO writes each statistic in a CSV column named after it, with the unit the model gives."""
    diagnostics = LoopTrialDiagnostics(statistics={"accepted_steps": ModelStatistic(value=12, unit="-")})

    assert diagnostics.statistics["accepted_steps"].unit == "-"
    with pytest.raises(ValidationError):
        ModelStatistic(value=1.0, unit="")
    with pytest.raises(ValidationError):
        LoopTrialDiagnostics(statistics={"accepted steps [-]": ModelStatistic(value=12, unit="-")})


def test_a_model_reports_how_closely_it_conserves_mass() -> None:
    """The mass tolerance is the model's to report: required, and a fraction strictly between 0 and 1."""
    with pytest.raises(ValidationError, match="mass_rate_rel_tol"):
        LoopSettings.model_validate(EXAMPLE_SETTINGS)
    for tolerance in (0.0, 1.0):
        with pytest.raises(ValidationError, match="mass_rate_rel_tol"):
            LoopSettings.model_validate({**EXAMPLE_SETTINGS, "mass_rate_rel_tol": tolerance})


def test_a_model_is_taken_to_represent_any_phase_and_name_no_sources_unless_it_says_so() -> None:
    """Without ``liquid_only`` and ``setting_sources``, TANGO judges no phase and names its own settings."""
    settings = LoopSettings.model_validate({**EXAMPLE_SETTINGS, "mass_rate_rel_tol": 1e-3})

    assert not settings.liquid_only
    assert settings.setting_sources == {}


def test_a_setting_source_names_a_site_setting() -> None:
    """Sources are keyed by site setting, over REST as in process; another key is refused."""
    settings = LoopSettings.model_validate_json(
        LoopSettings.model_validate(
            {
                **EXAMPLE_SETTINGS,
                "mass_rate_rel_tol": 1e-3,
                "setting_sources": {SiteSetting.ROCK_DENSITY: "material.solid.density"},
            },
        ).model_dump_json(),
    )
    assert settings.setting_sources == {SiteSetting.ROCK_DENSITY: "material.solid.density"}

    with pytest.raises(ValidationError, match="setting_sources"):
        LoopSettings.model_validate(
            {**EXAMPLE_SETTINGS, "mass_rate_rel_tol": 1e-3, "setting_sources": {"rock_colour": "x"}},
        )
