# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Check a surface-plant module against its contract, in process and over the REST API.

``check_surface_plant_module`` asks the module's model for its settings and evaluates the case's
points, then the first point alone, then the points again. It checks what the contract says of
the settings, that each point gets one result in order, that a unit that is off takes no brine,
and that the model keeps nothing between calls. Then it serves the module with the SDK's server,
in memory, and checks that the same calls over the REST API give exactly the same messages.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fastapi.testclient import TestClient

from tango_module_sdk.conformance.shared import (
    answer,
    close_session,
    expect,
    expect_same_over_rest,
)
from tango_module_sdk.contract.routes import CREATE_SESSION, EVALUATE
from tango_module_sdk.contract.surface_plant import (
    OperatingPoints,
    PlantEvaluateRequest,
    PlantEvaluateResponse,
    PlantMode,
    PlantResults,
    PlantSessionCreated,
    PlantSettings,
    PlantSetup,
)
from tango_module_sdk.modules import SurfacePlantModule
from tango_module_sdk.server import create_surface_plant_app

Evaluate = Callable[[OperatingPoints], PlantResults]
"""Evaluate a batch of points with a plant, in process or over the REST API."""


@dataclass(frozen=True)
class PlantCase:
    """What the check of a plant module runs: a session's setup and a batch of operating points."""

    setup: PlantSetup
    """The session's setup: a template of the module's, and the brine."""
    points: OperatingPoints
    """The points to evaluate, in modes the module supports; ``off`` among them checks that mode too."""

    def __post_init__(self) -> None:
        """Refuse a case that would evaluate nothing.

        Raises:
            ValueError: The batch holds no point.
        """
        if not self.points.points:
            raise ValueError("A plant case needs at least one operating point.")


@dataclass(frozen=True)
class PlantRun:
    """What one plant answered along the check's sequence of calls."""

    settings: PlantSettings
    """The settings it reported for the case's setup."""
    batch: PlantResults
    """The results of the case's points."""
    first_point: PlantResults
    """The result of the first point alone."""
    again: PlantResults
    """The results of the case's points, evaluated once more."""


def run_case(settings: PlantSettings, evaluate: Evaluate, case: PlantCase) -> PlantRun:
    """Run the check's sequence of evaluations with ``evaluate`` and return what it answered."""
    batch = evaluate(case.points)
    first_point = evaluate(OperatingPoints(points=case.points.points[:1]))
    return PlantRun(settings, batch, first_point, again=evaluate(case.points))


def evaluated_over_rest(module: SurfacePlantModule, template_dir: Path, case: PlantCase) -> PlantRun:
    """Serve the module with the SDK's server, in memory, and run the check's sequence through its routes."""
    app = create_surface_plant_app(lambda: module.create(template_dir), module.name)
    with TestClient(app) as client:
        created = answer(client, CREATE_SESSION, PlantSessionCreated, body=case.setup)

        def evaluate(points: OperatingPoints) -> PlantResults:
            request = PlantEvaluateRequest(inputs=points)
            return answer(client, EVALUATE, PlantEvaluateResponse, created.session_id, request).result

        run = run_case(created.settings, evaluate, case)
        close_session(client, created.session_id)
    return run


def expect_settings_keep_the_contract(settings: PlantSettings) -> None:
    """Expect ``off`` among the modes, and inputs and ranges for the named modes only."""
    expect(
        PlantMode.OFF in settings.modes,
        f"A surface plant names off among its modes; it names {[str(mode) for mode in settings.modes]}.",
    )
    unnamed = (set(settings.required_inputs) | set(settings.validity)) - set(settings.modes)
    expect(
        not unnamed,
        "required_inputs and validity cover only the modes the plant names; they also cover "
        f"{sorted(str(mode) for mode in unnamed)}.",
    )


def expect_the_case_fits(settings: PlantSettings, case: PlantCase) -> None:
    """Expect the case's points to ask only for modes the plant names."""
    asked = {point.mode for point in case.points.points} - set(settings.modes)
    expect(
        not asked,
        f"The case asks for the modes {sorted(str(mode) for mode in asked)}, which the plant does not name.",
    )


def expect_one_result_per_point(results: PlantResults, points: OperatingPoints) -> None:
    """Expect one result per point, in the points' order, and no brine taken by a unit that is off."""
    expect(
        len(results.points) == len(points.points),
        f"A surface plant returns one result per point: {len(points.points)} points "
        f"gave {len(results.points)} results.",
    )
    for index, (point, result) in enumerate(zip(points.points, results.points, strict=True)):
        expect(
            result.mode == point.mode,
            f"Results come in the order of the points: result {index} is in mode {result.mode}, "
            f"its point asked for {point.mode}.",
        )
        # Off means none at all, so exactly zero rather than close to it.
        expect(
            point.mode is not PlantMode.OFF or result.brine_used_mass_rate == 0.0,
            f"A unit that is off takes no brine: result {index} used {result.brine_used_mass_rate} kg/s.",
        )


def check_surface_plant_module(module: SurfacePlantModule, template_dir: Path, case: PlantCase) -> None:
    """Check that ``module`` keeps the surface-plant contract, in process and over the REST API.

    Args:
        module: The module's entry, as its package registers it.
        template_dir: The module's template folder, which holds ``case.setup.template``.
        case: The setup and the points to evaluate.

    Raises:
        ConformanceError: The module breaks a rule of the contract; the message names it.
    """
    model = module.create(template_dir)
    settings = model.describe(case.setup)
    expect_settings_keep_the_contract(settings)
    expect_the_case_fits(settings, case)
    in_process = run_case(settings, model.evaluate, case)
    expect_one_result_per_point(in_process.batch, case.points)
    expect(
        in_process.again == in_process.batch,
        "A surface plant keeps nothing between calls: the same points gave different results "
        "after another evaluation.",
    )
    expect_same_over_rest(evaluated_over_rest(module, template_dir, case), in_process)
