# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Check that a module keeps its contract, in process and over the REST API: one check per contract.

A module's own tests call its contract's check with the module's entry, its template folder and a
case of the module's choosing::

    from tango_module_sdk.conformance import PlantCase, check_surface_plant_module

    def test_my_plant_keeps_the_surface_plant_contract() -> None:
        check_surface_plant_module(MY_PLANT, TEMPLATE_DIR, PlantCase(setup=SETUP, points=POINTS))

Each check runs the model in the test's process, then serves it with the SDK's own server in
memory (FastAPI's ``TestClient``: no port, no TANGO) and expects exactly the same answers over
the REST API. A broken rule raises ``ConformanceError``, an ``AssertionError`` naming the rule.
The checks need the ``server`` extra and the HTTP client of Starlette's ``TestClient``
(``httpx`` or ``httpx2``), which a module's test dependencies bring.
"""

from __future__ import annotations

from tango_module_sdk.conformance.shared import ConformanceError
from tango_module_sdk.conformance.subsurface_loop import LoopCase, check_subsurface_loop_module
from tango_module_sdk.conformance.surface_plant import PlantCase, check_surface_plant_module

__all__ = [
    "ConformanceError",
    "LoopCase",
    "PlantCase",
    "check_subsurface_loop_module",
    "check_surface_plant_module",
]
