# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How the loop wrapper treats a loop module's diagnostics.

The wrapper reads the module's statistics and well profile through ``diagnostics()``, which the
module answers with the subsurface-loop contract's ``LoopTrialDiagnostics``. The module here is
the profiled stand-in loop (``tests/profiled_loop.py``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from external_model_examples import example_common
from profiled_loop import PROFILED_LOOP_NAME, ProfiledLoop
from test_model_wrapper_lifecycle import LoopWrapperDriver

from tango_core.core.errors import ConvergenceError


def test_a_trial_whose_diagnostics_cannot_be_read_leaves_nothing_to_accept(
    profiled_loop: type[ProfiledLoop],
    profiled_loop_template: Path,
) -> None:
    """A trial counts only once everything about it is recorded; otherwise accept refuses, as after any failure.

    The module's own convergence error reaches TANGO as ``ConvergenceError``.
    """
    driver = LoopWrapperDriver(profiled_loop_template)
    driver.prepare(example_common())
    driver.trial()

    profiled_loop.unreadable_diagnostics = True
    with pytest.raises(ConvergenceError, match="diagnostics"):
        driver.trial()

    with pytest.raises(RuntimeError, match=f"no {PROFILED_LOOP_NAME} trial to accept"):
        driver.accept()
