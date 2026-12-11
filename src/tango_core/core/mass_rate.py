# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The circuit's mass flow rate over a run: the ``sim_config.mass_rate`` setting.

The rate is one of three schemes (``MassRateScheme``):

- ``constant``: one rate for the whole run. A bare number,
  ``mass_rate: 147.0``, is shorthand for it.
- ``schedule``: rates at given times, linear between them and held flat
  before the first time and after the last.
- ``polynomial``: ``c0 + c1·τ + c2·τ² + ...`` in normalized time
  ``τ = t / duration``, held at its value at ``duration`` after it. Every
  coefficient is in kg/s: ``c0`` is the rate at the start, and ``c_k`` the
  size of the k-th term at ``duration``.

The circuit carries one rate per sync interval: the schedule's time average
over the interval (``MassRate.mean_over``), so the mass a run circulates is
the schedule's, whatever the grid. Times are in seconds from the start of
operation, as in ``tango_core.core.time_stepping``.

A rate must be positive over the whole run. A schedule's values are
validated positive, but a polynomial can dip to zero or below between its
ends; ``minimum_over`` finds its lowest rate exactly, and ``Workflow``
raises ``MassRateError`` if it is not positive (see
``check_mass_rate_positive``).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, model_validator

from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.errors import MassRateError


class MassRateScheme(StrEnum):
    """How ``sim_config.mass_rate`` varies over a run."""

    CONSTANT = "constant"
    """One rate for the whole run."""
    SCHEDULE = "schedule"
    """Rates at given times, linear between them."""
    POLYNOMIAL = "polynomial"
    """A polynomial in time normalized by a duration, held flat after it."""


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

    def minimum_over(self, t_end: float) -> tuple[float, float]:
        """``(time, rate)`` of the lowest rate from 0 to ``t_end``: the rate, at time 0."""
        return 0.0, self.value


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

    def minimum_over(self, t_end: float) -> tuple[float, float]:
        """``(time, rate)`` of the lowest rate from 0 to ``t_end``: at one of the breakpoints or ends."""
        candidates = [0.0, *(t for t in self.times if 0.0 < t < t_end), t_end]
        return min(((t, self.at(t)) for t in candidates), key=lambda point: point[1])


class MassRatePolynomial(BaseModel):
    """A mass flow rate polynomial in normalized time, held at its end value after ``duration``.

    ``rate(t) = Σ coefficients[k] · (t / duration)^k`` for ``t ≤ duration``,
    and ``rate(duration)`` after it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    scheme: Literal[MassRateScheme.POLYNOMIAL]
    """Scheme selector, ``polynomial``."""
    coefficients: list[float] = Field(min_length=1)
    """Coefficients of ``1, τ, τ², ...`` with ``τ = t / duration`` (kg/s each)."""
    duration: PositiveFloat
    """Time over which the polynomial applies (s since the start of operation); the rate holds after it."""

    @property
    def is_constant(self) -> bool:
        """Whether every coefficient but the first is zero, so the rate never changes."""
        return all(c == 0.0 for c in self.coefficients[1:])

    def _tau(self, t: float) -> float:
        """Normalized time, clamped to [0, 1]."""
        return min(max(t, 0.0), self.duration) / self.duration

    def at(self, t: float) -> float:
        """The rate at time ``t`` (kg/s)."""
        tau = self._tau(t)
        return sum(c * tau**k for k, c in enumerate(self.coefficients))

    def _integral_to(self, tau: float) -> float:
        """∫₀^τ of the polynomial in τ (kg/s times normalized time)."""
        return sum(c * tau ** (k + 1) / (k + 1) for k, c in enumerate(self.coefficients))

    def mean_over(self, t_start: float, t_end: float) -> float:
        """Time average of the rate from ``t_start`` to ``t_end`` (kg/s), exact from the antiderivative.

        Raises:
            ValueError: ``t_end`` is not after ``t_start``.
        """
        if t_end <= t_start:
            raise ValueError(f"mean_over needs t_end > t_start; got {t_start:.6g} s to {t_end:.6g} s.")
        # Up to `duration` the polynomial's own integral; after it, the end value held flat.
        a, b = min(max(t_start, 0.0), self.duration), min(max(t_end, 0.0), self.duration)
        inside = self.duration * (self._integral_to(b / self.duration) - self._integral_to(a / self.duration))
        held = self.at(self.duration) * (max(t_end, self.duration) - max(t_start, self.duration))
        before = self.at(0.0) * (min(t_end, 0.0) - min(t_start, 0.0))
        return (before + inside + held) / (t_end - t_start)

    def minimum_over(self, t_end: float) -> tuple[float, float]:
        """``(time, rate)`` of the lowest rate from 0 to ``t_end``.

        Exact: the minimum of a polynomial over an interval is at an end or
        at a real root of its derivative inside it; after ``duration`` the
        rate is flat at its value there.
        """
        tau_end = self._tau(t_end)
        candidates = [0.0, tau_end]
        if len(self.coefficients) > 2:
            # The derivative's coefficients, highest power first, as np.roots wants them.
            derivative = [k * c for k, c in enumerate(self.coefficients)][1:]
            roots = np.roots(derivative[::-1])
            candidates += [float(r.real) for r in roots if abs(r.imag) < 1e-12 and 0.0 < r.real < tau_end]
        tau, rate = min(
            ((tau, self.at(tau * self.duration)) for tau in candidates),
            key=lambda point: point[1],
        )
        return tau * self.duration, rate


AnyMassRate = ConstantMassRate | MassRateSchedule | MassRatePolynomial
"""Any mass-rate scheme, as a type."""

MassRate = Annotated[AnyMassRate, Field(discriminator="scheme")]
"""Any mass-rate scheme, selected by its ``scheme`` field."""


def as_mass_rate(value: float | AnyMassRate) -> AnyMassRate:
    """A bare number as a ``ConstantMassRate``; a scheme unchanged."""
    if isinstance(value, ConstantMassRate | MassRateSchedule | MassRatePolynomial):
        return value
    return ConstantMassRate(value=float(value))


def check_mass_rate_positive(mass_rate: AnyMassRate, t_end: float) -> None:
    """Refuse a rate that is zero or negative anywhere from the start of operation to ``t_end`` (s).

    Raises:
        MassRateError: The lowest rate over the run is not positive.
    """
    t_min, rate_min = mass_rate.minimum_over(t_end)
    if rate_min <= 0.0:
        raise MassRateError(
            f"sim_config.mass_rate ({mass_rate.scheme}) falls to {rate_min:.6g} kg/s at "
            f"{t_min / YEAR_TO_SECOND:.3g} years; the rate must be positive over the whole run.",
        )
