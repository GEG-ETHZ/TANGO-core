# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The surface plant's settings name its inputs by type, never by free text."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tango_module_sdk.contract.envelope import ContractVersion
from tango_module_sdk.contract.surface_plant import (
    SURFACE_PLANT,
    InputRange,
    OperatingPoint,
    PlantInput,
    PlantMode,
    PlantSettings,
)


def test_the_plant_inputs_are_the_operating_point_fields_but_its_mode() -> None:
    """Every input a module can name is a field of an operating point, and every field but the mode is one."""
    assert {str(name) for name in PlantInput} == set(OperatingPoint.model_fields) - {"mode"}


def test_a_range_for_an_input_the_contract_does_not_know_is_refused() -> None:
    """A misspelled input is refused where it enters, not when TANGO looks for it."""
    with pytest.raises(ValidationError, match="input"):
        InputRange.model_validate({"input": "brine_temperature", "minimum": 350.0, "maximum": 450.0})


def test_settings_that_require_an_input_the_contract_does_not_know_are_refused() -> None:
    """A mode's required inputs are inputs of the contract."""
    with pytest.raises(ValidationError, match="required_inputs"):
        PlantSettings.model_validate(
            {
                "model": "A plant",
                "model_version": "1",
                "unit": "one unit",
                "modes": [PlantMode.POWER, PlantMode.OFF],
                "required_inputs": {PlantMode.POWER: ["brine_temperature"], PlantMode.OFF: []},
                "validity": {},
            },
        )


def test_typed_input_names_are_a_new_major_version() -> None:
    """Refusing input names the contract accepted before is not an optional answer field: a new major."""
    assert SURFACE_PLANT.version == ContractVersion(major=1, minor=0)
