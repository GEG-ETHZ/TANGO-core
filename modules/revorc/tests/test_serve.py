# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The RevORC server's routes, through the SDK's server, and its command line."""

from __future__ import annotations

from collections.abc import Generator
from http import HTTPStatus
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from points import HEAT_POINT, OFF_POINT, POWER_POINT, TEMPLATE, TEMPLATE_DIR

from tango_module_sdk.contract.routes import CREATE_SESSION, EVALUATE, INFO
from tango_module_sdk.contract.surface_plant import OperatingPoints, PlantResults, PlantSetup
from tango_revorc_module.plant import RevOrcPlant
from tango_revorc_module.serve import main, revorc_app

BATCH = OperatingPoints(points=[POWER_POINT, HEAT_POINT, OFF_POINT])


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """A client of the RevORC server, reading the shipped templates, that sees error answers as a client does."""
    with TestClient(revorc_app(TEMPLATE_DIR), raise_server_exceptions=False) as test_client:
        yield test_client


def open_session(client: TestClient, template: str = TEMPLATE, fluid: str = "H2O") -> Any:
    """Open a session and return the answer."""
    return client.post(
        CREATE_SESSION.path,
        json=PlantSetup(template=template, fluid=fluid).model_dump(mode="json"),
    )


def test_server_speaks_the_surface_plant_contract(client: TestClient) -> None:
    """The server announces the surface-plant contract, RevORC and stateless trials."""
    info = client.get(INFO.path).json()

    assert info == {
        "contract": "surface-plant",
        "contract_version": "2",
        "model": "RevORCHP-SM",
        "trial_mode": "stateless",
    }


def test_evaluation_over_the_routes_equals_the_module_in_process(client: TestClient) -> None:
    """A batch evaluated through the routes equals the module's own results, with the server's time in the header."""
    session_id = open_session(client).json()["session_id"]
    module = RevOrcPlant(TEMPLATE_DIR)
    module.describe(PlantSetup(template=TEMPLATE, fluid="H2O"))

    answer = client.post(
        EVALUATE.path_for(session_id),
        json={"inputs": BATCH.model_dump(mode="json")},
    )

    assert answer.status_code == HTTPStatus.OK
    assert "app;dur=" in answer.headers["Server-Timing"]
    assert PlantResults.model_validate(answer.json()["result"]) == module.evaluate(BATCH)


def test_missing_template_is_a_configuration_error(client: TestClient) -> None:
    """Opening a session with a template the server lacks answers with a configuration error."""
    answer = open_session(client, template="absent.yaml")

    assert answer.json()["error"]["kind"] == "configuration"


def test_point_revorc_cannot_run_is_a_physics_error(client: TestClient) -> None:
    """A point RevORC refuses answers with a physics error."""
    session_id = open_session(client).json()["session_id"]
    point = POWER_POINT.model_copy(update={"brine_min_outlet_temperature": 383.15})
    batch = OperatingPoints(points=[point]).model_dump(mode="json")

    answer = client.post(EVALUATE.path_for(session_id), json={"inputs": batch})

    assert answer.json()["error"]["kind"] == "physics"


def test_command_refuses_a_missing_template_folder(tmp_path: Path) -> None:
    """The command stops before serving when its template folder does not exist."""
    with pytest.raises(SystemExit):
        main(["--template-dir", str(tmp_path / "absent")])
