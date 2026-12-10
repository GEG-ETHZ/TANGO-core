# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RevORC keeps the surface-plant contract, in process and over the REST API."""

from __future__ import annotations

from points import HEAT_POINT, OFF_POINT, POWER_POINT, TEMPLATE, TEMPLATE_DIR

from tango_module_sdk.conformance import PlantCase, check_surface_plant_module
from tango_module_sdk.contract.surface_plant import OperatingPoints, PlantSetup
from tango_revorc_module.module import REVORC


def test_revorc_keeps_the_surface_plant_contract() -> None:
    """RevORC names off, answers each point in order, keeps nothing between calls, and the REST API answers alike."""
    case = PlantCase(
        setup=PlantSetup(template=TEMPLATE, fluid="H2O"),
        points=OperatingPoints(points=[POWER_POINT, HEAT_POINT, OFF_POINT]),
    )

    check_surface_plant_module(REVORC, TEMPLATE_DIR, case)
