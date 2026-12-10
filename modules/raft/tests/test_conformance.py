# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RAFT keeps the subsurface-loop contract, in process and over the REST API, on TANGO's fake RAFT."""

from __future__ import annotations

from pathlib import Path

import pytest
from fake_raft_model import FakeRaftModel
from loop_examples import GEOMETRY, ONE_YEAR, trial_inputs

from tango_module_sdk.conformance import LoopCase, check_subsurface_loop_module
from tango_module_sdk.contract.subsurface_loop import LoopSetup
from tango_raft_module.module import RAFT


@pytest.mark.usefixtures("fake_raft")
def test_raft_keeps_the_subsurface_loop_contract(raft_template: Path) -> None:
    """Trials restart from the committed state, a commit keeps the last one, and the REST API answers alike."""
    case = LoopCase(
        setup=LoopSetup(template=raft_template.name, geometry=GEOMETRY),
        inputs=trial_inputs(),
        other_inputs=trial_inputs(injection_temperature=350.0),
        step_s=ONE_YEAR,
    )

    check_subsurface_loop_module(RAFT, raft_template.parent, case)

    assert len(FakeRaftModel.instances) == 3
