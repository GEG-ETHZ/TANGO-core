# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's phase check of a liquid-only loop model's outlet (``tango_core.external.loop_checks``)."""

from __future__ import annotations

import pytest

from tango_core.external.loop_checks import not_liquid_reason


@pytest.mark.parametrize(
    ("P", "T", "is_liquid"),
    [
        (1.0e6, 400.0, True),  # compressed liquid below the critical pressure
        (1.0e6, 500.0, False),  # boiling at 1 MPa (saturation ~453 K)
        (3.0e7, 500.0, True),  # above the critical pressure, below the critical temperature: can't boil
        (3.0e7, 700.0, False),  # supercritical
    ],
)
def test_the_liquid_check_handles_pressures_above_critical(P: float, T: float, is_liquid: bool) -> None:
    """Deep well nodes sit above water's critical pressure, where there is no saturation temperature."""
    assert (not_liquid_reason("H2O", P, T, "HEOS") is None) is is_liquid
