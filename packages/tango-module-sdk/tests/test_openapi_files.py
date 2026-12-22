# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Each contract's published OpenAPI file is the document every server of that contract serves."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_modules import OffPlant

from tango_module_sdk.contract.subsurface_loop import SUBSURFACE_LOOP
from tango_module_sdk.contract.surface_plant import SURFACE_PLANT
from tango_module_sdk.server import (
    CONTRACT_DOCUMENTS,
    ContractDocument,
    contract_title,
    create_surface_plant_app,
)

OPENAPI_DIR = Path(__file__).resolve().parents[1] / "openapi"
"""Where the SDK publishes one OpenAPI file per contract."""
WRITE_COMMAND = "uv run python tools/gen_openapi.py"
"""The command, from the repository root, that writes the files again."""


def published(document: ContractDocument) -> Any:
    """Return the published file of ``document``'s contract, as parsed JSON."""
    return json.loads((OPENAPI_DIR / document.file_name).read_text(encoding="utf-8"))


def test_there_is_one_document_per_contract() -> None:
    """The subsurface loop and the surface plant each have their document, named after the contract."""
    assert [document.contract for document in CONTRACT_DOCUMENTS] == [SUBSURFACE_LOOP, SURFACE_PLANT]
    assert [document.file_name for document in CONTRACT_DOCUMENTS] == [
        "subsurface-loop.json",
        "surface-plant.json",
    ]


@pytest.mark.parametrize("document", CONTRACT_DOCUMENTS, ids=lambda document: document.contract.name)
def test_each_published_file_is_its_contracts_document(document: ContractDocument) -> None:
    """The committed file equals the document the SDK builds now; write it again after a contract change."""
    assert published(document) == document.build(), f"Run {WRITE_COMMAND} to publish the changed contract."


@pytest.mark.parametrize("document", CONTRACT_DOCUMENTS, ids=lambda document: document.contract.name)
def test_a_document_names_its_contract_and_version(document: ContractDocument) -> None:
    """The title names the contract, not a model, and the version is the contract's."""
    info = document.build()["info"]

    assert info["title"] == contract_title(document.contract)
    assert info["version"] == str(document.contract.version)


def test_a_modules_server_serves_its_contracts_document_under_its_models_title(tmp_path: Path) -> None:
    """A server differs from its contract's document only in the title, which names the model it serves."""
    app = create_surface_plant_app(lambda: OffPlant(tmp_path), model_name="off plant")
    served = TestClient(app).get("/openapi.json").json()
    (plant_document,) = (d for d in CONTRACT_DOCUMENTS if d.contract is SURFACE_PLANT)
    document = plant_document.build()

    assert served["info"]["title"] == "TANGO surface-plant model: off plant"
    assert {**served, "info": document["info"]} == document


@pytest.mark.parametrize(
    ("document", "messages"),
    [
        (CONTRACT_DOCUMENTS[0], {"LoopSessionCreated", "LoopTrialRequest", "LoopTrialResponse"}),
        (CONTRACT_DOCUMENTS[1], {"PlantSessionCreated", "PlantEvaluateRequest", "PlantEvaluateResponse"}),
    ],
    ids=[SUBSURFACE_LOOP.name, SURFACE_PLANT.name],
)
def test_a_documents_messages_carry_the_contracts_names(
    document: ContractDocument,
    messages: set[str],
) -> None:
    """A client generated from the document gets the contract's message names, never a generated generic name."""
    names = set(document.build()["components"]["schemas"])

    assert messages <= names
    assert sorted(name for name in names if "_" in name) == []
