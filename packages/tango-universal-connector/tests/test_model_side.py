# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The model's side of the connector imports no tango-core, so a model server can run without it."""

from __future__ import annotations

import subprocess
import sys

MODEL_SIDE = [
    "tango_universal_connector",
    "tango_universal_connector.contract",
    "tango_universal_connector.contract.envelope",
    "tango_universal_connector.contract.surface_plant",
    "tango_universal_connector.sessions",
    "tango_universal_connector.server",
    "tango_universal_connector.timing",
]
"""What a model server imports: the contract layer and the server kit."""


def import_without_tango_core(module: str) -> subprocess.CompletedProcess[str]:
    """Import ``module`` in a fresh interpreter in which importing tango_core fails."""
    script = f"import sys; sys.modules['tango_core'] = None; import {module}"
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_the_contract_layer_and_server_kit_import_without_tango_core() -> None:
    """Every module a model server needs imports while tango_core cannot be imported."""
    failures = {
        m: done.stderr.strip().splitlines()[-1]
        for m in MODEL_SIDE
        if (done := import_without_tango_core(m)).returncode
    }

    assert failures == {}


def test_tangos_side_needs_tango_core() -> None:
    """The client needs tango-core, which shows the check above really blocks it."""
    done = import_without_tango_core("tango_universal_connector.client")

    assert done.returncode != 0
    assert "tango_core" in done.stderr
