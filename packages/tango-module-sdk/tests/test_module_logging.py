# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A module's log level, held for each call of a session and for that call alone."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest

from tango_module_sdk.contract.envelope import EvaluateRequest, LogLevel
from tango_module_sdk.contract.surface_plant import (
    SURFACE_PLANT,
    OperatingPoints,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
)
from tango_module_sdk.module_logging import logging_at, module_logger
from tango_module_sdk.sessions import SessionRegistry

SETUP = PlantSetup(template="plant.yaml", fluid="H2O")
"""What the tests open a session with."""


class LevelRecordingPlant:
    """An always-off plant that records the level of its package's logger whenever it is called."""

    def __init__(self) -> None:
        """Record nothing yet."""
        self.levels: list[int] = []

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Record the level, and report a plant that supports only ``off``."""
        del setup
        self.levels.append(module_logger(self).getEffectiveLevel())
        return PlantSettings(
            model="off",
            model_version="1",
            unit="nothing",
            modes=[PlantMode.OFF],
            required_inputs={PlantMode.OFF: []},
            validity={PlantMode.OFF: []},
        )

    def evaluate(self, inputs: OperatingPoints) -> PlantResults:
        """Record the level, and answer nothing for no points."""
        del inputs
        self.levels.append(module_logger(self).getEffectiveLevel())
        return PlantResults(points=[])


@pytest.fixture
def plant_logger() -> Iterator[logging.Logger]:
    """Return the logger of the plant's package (this test file) at WARNING, restored afterwards."""
    logger = module_logger(LevelRecordingPlant())
    previous = logger.level
    logger.setLevel(logging.WARNING)
    yield logger
    logger.setLevel(previous)


def test_the_module_logger_is_its_packages() -> None:
    """A model's logger is named after the top-level package that defines its class."""
    assert module_logger(LevelRecordingPlant()).name == __name__.partition(".")[0]


def test_a_level_holds_inside_the_block_and_is_restored_after(plant_logger: logging.Logger) -> None:
    """``logging_at`` sets the module's level for the block only."""
    plant = LevelRecordingPlant()

    with logging_at(plant, LogLevel.DEBUG):
        inside = plant_logger.level

    assert inside == logging.DEBUG
    assert plant_logger.level == logging.WARNING


def test_no_level_leaves_the_modules_own(plant_logger: logging.Logger) -> None:
    """Without a level, the module keeps the level its process gave it."""
    with logging_at(LevelRecordingPlant(), None):
        assert plant_logger.level == logging.WARNING


def test_every_call_of_a_session_runs_at_the_sessions_level(plant_logger: logging.Logger) -> None:
    """The level a session was opened with holds while its model describes and evaluates."""
    plant = LevelRecordingPlant()
    sessions = SessionRegistry(lambda: plant, SURFACE_PLANT)

    created = sessions.create(SETUP, LogLevel.DEBUG)
    sessions.evaluate(created.session_id, EvaluateRequest[OperatingPoints](inputs=OperatingPoints(points=[])))

    assert plant.levels == [logging.DEBUG, logging.DEBUG]
    assert plant_logger.level == logging.WARNING


def test_two_sessions_keep_their_own_levels(plant_logger: logging.Logger) -> None:
    """Each session's calls run at its own level, whatever the other session asked for."""
    plants = [LevelRecordingPlant(), LevelRecordingPlant()]
    built = iter(plants)
    sessions = SessionRegistry(lambda: next(built), SURFACE_PLANT)
    request = EvaluateRequest[OperatingPoints](inputs=OperatingPoints(points=[]))

    quiet = sessions.create(SETUP, LogLevel.ERROR)
    loud = sessions.create(SETUP, LogLevel.DEBUG)
    sessions.evaluate(quiet.session_id, request)
    sessions.evaluate(loud.session_id, request)

    assert plants[0].levels == [logging.ERROR, logging.ERROR]
    assert plants[1].levels == [logging.DEBUG, logging.DEBUG]
    assert plant_logger.level == logging.WARNING
