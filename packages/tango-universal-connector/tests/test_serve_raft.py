# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The command that serves RAFT: ``tango-universal-connector-serve-raft``."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tango_module_sdk.contract.routes import INFO
from tango_universal_connector.serve_raft import main, raft_app


def test_a_missing_template_is_refused_before_the_server_starts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The server checks its RAFT template when it starts, not on the first session."""
    with pytest.raises(SystemExit) as exited:
        main(["--template", str(tmp_path / "missing.yaml")])

    assert exited.value.code == 2
    assert "missing.yaml" in capsys.readouterr().err


def test_the_raft_server_reports_raft_under_the_loop_contract(raft_template: Path) -> None:
    """The app serves RAFT under the subsurface-loop contract."""
    info = TestClient(raft_app(raft_template, verbosity="quiet")).get(INFO.path).json()

    assert info["model"] == "RAFT"
    assert info["contract"] == "subsurface-loop"
