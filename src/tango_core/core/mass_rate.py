# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The circuit's mass flow rate over a run: the ``sim_config.mass_rate`` setting.

The rate is one of two schemes (``MassRateScheme``):

- ``constant``: one rate for the whole run. A bare number,
  ``mass_rate: 147.0``, is shorthand for it.
- ``schedule``: rates at given times, linear between them and held flat
  before the first time and after the last.

The circuit carries one rate per sync interval: the schedule's time average
over the interval (``MassRate.mean_over``), so the mass a run circulates is
the schedule's, whatever the grid. Times are in seconds from the start of
operation, as in ``tango_core.core.time_stepping``.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, model_validator


class MassRateScheme(StrEnum):
    """How ``sim_config.mass_rate`` varies over a run."""

    CONSTANT = "constant"
    """One rate for the whole run."""
    SCHEDULE = "schedule"
    """Rates at given times, linear between them."""


class ConstantMassRate(BaseModel):
    """One mass flow rate for the whole run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scheme: Literal[MassRateScheme.CONSTANT] = MassRateScheme.CONSTANT
    """Scheme selector, ``constant``."""
    value: float
    """Mass flow rate (kg/s)."""

    @property
    def is_constant(self) -> bool:
        """Always true."""
        return True

    def mean_over(self, t_start: float, t_end: float) -> float:
        """The rate (kg/s), whatever the interval."""
        return self.value


class MassRateSchedule(BaseModel):
    """Mass flow rates at given times, linear between them and flat outside them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scheme: Literal[MassRateScheme.SCHEDULE]
    """Scheme selector, ``schedule``."""
    times: list[NonNegativeFloat] = Field(min_length=1)
    """Times of the given rates (s since the start of operation), strictly increasing."""
    values: list[PositiveFloat] = Field(min_length=1)
    """Mass flow rate at each of ``times`` (kg/s)."""

    @model_validator(mode="after")
    def check_points(self) -> MassRateSchedule:
        """Require one rate per time, at strictly increasing times.

        Returns:
            ``self`` unchanged.

        Raises:
            ValueError: ``times`` and ``values`` differ in length, or two
                consecutive times are equal or decreasing.
        """
        if len(self.times) != len(self.values):
            raise ValueError(
                f"mass_rate schedule has {len(self.times)} times and {len(self.values)} values; give one value per time.",
            )
        for earlier, later in zip(self.times, self.times[1:], strict=False):
            if later <= earlier:
                raise ValueError(
                    f"mass_rate schedule times must strictly increase; {later:.6g} s follows {earlier:.6g} s.",
                )
        return self

    @property
    def is_constant(self) -> bool:
        """Whether every value is the same, so the rate never changes."""
        return len(set(self.values)) == 1

    def at(self, t: float) -> float:
        """The rate at time ``t`` (kg/s): linear between the given points, flat outside them."""
        times, values = self.times, self.values
        if t <= times[0]:
            return values[0]
        if t >= times[-1]:
            return values[-1]
        k = next(i for i in range(1, len(times)) if t <= times[i])
        fraction = (t - times[k - 1]) / (times[k] - times[k - 1])
        return values[k - 1] + fraction * (values[k] - values[k - 1])

    def mean_over(self, t_start: float, t_end: float) -> float:
        """Time average of the rate from ``t_start`` to ``t_end`` (kg/s), exact for the piecewise-linear rate.

        Raises:
            ValueError: ``t_end`` is not after ``t_start``.
        """
        if t_end <= t_start:
            raise ValueError(f"mean_over needs t_end > t_start; got {t_start:.6g} s to {t_end:.6g} s.")
        # The rate is linear between consecutive breakpoints, so the trapezoid rule over them is exact.
        breaks = [t_start, *(t for t in self.times if t_start < t < t_end), t_end]
        total = sum(
            0.5 * (self.at(a) + self.at(b)) * (b - a) for a, b in zip(breaks, breaks[1:], strict=False)
        )
        return total / (t_end - t_start)


MassRate = Annotated[ConstantMassRate | MassRateSchedule, Field(discriminator="scheme")]
"""Any mass-rate scheme, selected by its ``scheme`` field."""


def as_mass_rate(value: float | ConstantMassRate | MassRateSchedule) -> ConstantMassRate | MassRateSchedule:
    """A bare number as a ``ConstantMassRate``; a scheme unchanged."""
    if isinstance(value, ConstantMassRate | MassRateSchedule):
        return value
    return ConstantMassRate(value=float(value))
