# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A module's entry: the contract it implements, and the interface its model is checked against."""

from __future__ import annotations

from pathlib import Path

from tango_module_sdk.contract.subsurface_loop import SUBSURFACE_LOOP
from tango_module_sdk.contract.surface_plant import (
    SURFACE_PLANT,
    OperatingPoints,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
)
from tango_module_sdk.modules import SubsurfaceLoopModule, SurfacePlantModule
from tango_module_sdk.sessions import RepeatableModel, StatelessModel


class OffPlant:
    """A plant that is always off: the least a surface-plant model implements."""

    def __init__(self, template_dir: Path) -> None:
        """Keep nothing from ``template_dir``; the plant has no templates to read."""
        del template_dir

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Report a plant that supports only ``off``."""
        del setup
        return PlantSettings(
            model="off",
            model_version="1",
            unit="nothing",
            modes=[PlantMode.OFF],
            required_inputs={PlantMode.OFF: []},
            validity={PlantMode.OFF: []},
        )

    def evaluate(self, inputs: OperatingPoints) -> PlantResults:
        """Return no results: the stand-in is never evaluated here."""
        del inputs
        return PlantResults(points=[])


OFF_PLANT = SurfacePlantModule(name="off plant", create=OffPlant)
"""The stand-in plant's entry, as its package would register it."""


def test_each_module_entry_type_carries_its_contract() -> None:
    """The contract comes with the entry's type, so a module cannot name the wrong one."""
    assert OFF_PLANT.contract is SURFACE_PLANT
    assert SubsurfaceLoopModule.contract is SUBSURFACE_LOOP


def test_a_model_is_checked_against_its_contracts_interface_at_run_time(tmp_path: Path) -> None:
    """A plant model has the stateless interface, and lacks the repeatable one's trials and commits."""
    model = OFF_PLANT.create(tmp_path)

    assert isinstance(model, StatelessModel)
    assert not isinstance(model, RepeatableModel)
