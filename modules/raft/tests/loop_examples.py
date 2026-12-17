# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The loop and trial inputs the RAFT module's tests share, as TANGO would send them."""

from __future__ import annotations

from tango_module_sdk.contract.subsurface_loop import (
    InjectionWellheadInputs,
    LoopGeometry,
    LoopTrialInputs,
    ProductionWellheadInputs,
)

ONE_YEAR = 31_536_000.0
"""One trial's length (s)."""
GEOMETRY = LoopGeometry(
    injection_length=8000.0,
    horizontal_length=4000.0,
    production_length=8000.0,
    diameter=0.311,
    pipe_roughness=5.5e-5,
)
"""A loop's well, as TANGO describes it; ``describe`` writes its size into the template."""


def trial_inputs(injection_temperature: float = 323.15) -> LoopTrialInputs:
    """Return one trial's inputs: 30 kg/s injected at ``injection_temperature`` (K), 70 bar at production."""
    return LoopTrialInputs(
        injection_wellhead=InjectionWellheadInputs(mass_rate=30.0, temperature=injection_temperature),
        production_wellhead=ProductionWellheadInputs(pressure=7.0e6),
    )


INPUTS = trial_inputs()
"""One trial's inputs: the injection's mass rate and temperature, the production pressure."""
