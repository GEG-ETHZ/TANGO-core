# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RevORC's entry, as TANGO finds it once the package is installed."""

from __future__ import annotations

from importlib.metadata import entry_points

from points import POWER_POINT, TEMPLATE, TEMPLATE_DIR

from tango_module_sdk.contract.surface_plant import OperatingPoints, PlantSetup
from tango_module_sdk.modules import MODULE_ENTRY_POINT_GROUP, SurfacePlantModule
from tango_module_sdk.sessions import StatelessModel
from tango_revorc_module.module import REVORC


def test_the_installed_package_registers_revorc_as_a_surface_plant() -> None:
    """The ``revorc`` entry point names ``REVORC``, a surface-plant module's entry."""
    (entry_point,) = entry_points(group=MODULE_ENTRY_POINT_GROUP).select(name="revorc")

    assert entry_point.load() is REVORC
    assert isinstance(REVORC, SurfacePlantModule)


def test_the_entry_builds_a_plant_that_evaluates_in_process() -> None:
    """``create`` builds the same plant the server serves, usable without the server."""
    plant = REVORC.create(TEMPLATE_DIR)

    assert isinstance(plant, StatelessModel)
    plant.describe(PlantSetup(template=TEMPLATE, fluid="H2O"))
    results = plant.evaluate(OperatingPoints(points=[POWER_POINT]))
    assert len(results.points) == 1
