# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's records of a loop model that do not depend on the model: its own statistics, by its names.

A loop model reports statistics about each trial under names it chooses, each with its unit
(``tango_module_sdk.contract.subsurface_loop.LoopTrialDiagnostics``). TANGO records and exports
them as given, without knowing what they mean.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from tango_module_sdk.contract.subsurface_loop import ModelStatistic


@dataclass
class ModelStatisticsHistory:
    """A loop model's own statistics: one list per name, with one value per recorded timestep."""

    values: dict[str, list[float]] = field(default_factory=dict)
    """Each statistic's value at each recorded timestep; NaN where the model did not report it."""
    units: dict[str, str] = field(default_factory=dict)
    """Each statistic's unit, as the model reported it."""
    timesteps: int = 0
    """How many timesteps have been recorded."""

    def record(self, statistics: Mapping[str, ModelStatistic]) -> None:
        """Append one timestep: each reported value under its name, NaN for a name not reported."""
        for name, statistic in statistics.items():
            self.values.setdefault(name, [math.nan] * self.timesteps).append(statistic.value)
            self.units[name] = statistic.unit
        self.timesteps += 1
        for column in self.values.values():
            if len(column) < self.timesteps:
                column.append(math.nan)
