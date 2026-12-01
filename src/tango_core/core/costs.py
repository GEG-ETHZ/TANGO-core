# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Types shared by the components that report costs and the economic component that combines them."""

from __future__ import annotations

from enum import StrEnum


class SizingBasis(StrEnum):
    """Which part of a component's run sizes its equipment and its output.

    The economic component passes one basis to every component, and each
    component reads it from its own steps, so components on different time
    grids need no common resampling.
    """

    AVERAGE = "average"
    """Time-weighted mean over the component's steps: each value counts by the length of its step."""
