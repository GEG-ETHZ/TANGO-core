# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO sets how much a module logs on its server, through the session it opens (``LOG_LEVEL_PARAMETER``)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from http import HTTPStatus
from pathlib import Path

import pytest
from external_model_examples import ONE_YEAR, example_geometry, example_trial_inputs
from fake_raft_model import FakeRaftModel
from fastapi.testclient import TestClient
from live_server import serving

from tango_module_sdk.contract.envelope import ErrorKind, LogLevel
from tango_module_sdk.contract.routes import CREATE_SESSION, LOG_LEVEL_PARAMETER
from tango_module_sdk.contract.surface_plant import (
    OperatingPoints,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
)
from tango_module_sdk.module_logging import module_logger
from tango_module_sdk.server import create_surface_plant_app
from tango_universal_connector.client import connect
from tango_universal_connector.plant_client import connect_surface_plant

SETUP = PlantSetup(config="plant.yaml", fluid="H2O")
"""What the tests open a plant session with."""
NO_POINTS = OperatingPoints(points=[])
"""An evaluation with nothing to evaluate."""


class LevelRecordingPlant:
    """An always-off plant that records the level of its package's logger whenever it is called."""

    levels: list[int] = []  # noqa: RUF012 -- shared on purpose: the server builds the instances

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Record the level, and report a plant that supports only ``off``."""
        del setup
        LevelRecordingPlant.levels.append(module_logger(self).getEffectiveLevel())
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
        LevelRecordingPlant.levels.append(module_logger(self).getEffectiveLevel())
        return PlantResults(points=[])


@pytest.fixture
def plant_server() -> Iterator[str]:
    """Serve the recording plant, its package logger at WARNING, on a real local port; yield the base URL."""
    LevelRecordingPlant.levels = []
    logger = module_logger(LevelRecordingPlant())
    previous = logger.level
    logger.setLevel(logging.WARNING)
    with serving(create_surface_plant_app(LevelRecordingPlant, model_name="recording plant")) as url:
        yield url
    logger.setLevel(previous)


def test_a_plant_session_runs_at_the_level_tango_asks_for(plant_server: str) -> None:
    """Every call of the session runs at TANGO's level for the module, on the server."""
    backend = connect_surface_plant(plant_server, LogLevel.DEBUG)

    backend.describe(SETUP)
    backend.evaluate(NO_POINTS)
    backend.close()

    assert LevelRecordingPlant.levels == [logging.DEBUG, logging.DEBUG]


def test_without_a_level_the_server_keeps_its_own(plant_server: str) -> None:
    """A session TANGO opens without a level leaves the module at the server's level."""
    backend = connect_surface_plant(plant_server)

    backend.describe(SETUP)
    backend.close()

    assert LevelRecordingPlant.levels == [logging.WARNING]


def test_tango_sets_rafts_verbosity_on_its_server(raft_server: str, fake_raft: type[FakeRaftModel]) -> None:
    """The RAFT module turns the level TANGO asked for into RAFT's verbosity when RAFT starts."""
    backend = connect(raft_server, LogLevel.DEBUG)

    backend.describe(example_geometry())
    backend.start(Path("unused: the server starts RAFT in its own run directory"), None)
    backend.trial(0.0, ONE_YEAR, example_trial_inputs())
    backend.close()

    assert [model.verbosity for model in fake_raft.instances] == ["full"]


def test_a_level_the_contract_does_not_name_is_refused() -> None:
    """An unknown level is a protocol error, before any model is built."""
    LevelRecordingPlant.levels = []
    client = TestClient(create_surface_plant_app(LevelRecordingPlant, model_name="recording plant"))

    answer = client.post(
        CREATE_SESSION.path,
        params={LOG_LEVEL_PARAMETER: "LOUD"},
        json=SETUP.model_dump(mode="json"),
    )

    assert answer.status_code == HTTPStatus.BAD_REQUEST
    assert answer.json()["error"]["kind"] == ErrorKind.PROTOCOL
    assert LevelRecordingPlant.levels == []
