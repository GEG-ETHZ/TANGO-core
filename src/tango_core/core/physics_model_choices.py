# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The selectable physics models, as enums that import nothing heavy.

The dispatch functions that map each member to its formula live in
``core/physics_models.py``, which loads the fluid backend. These enums live
here so that ``tango_core.config`` can name them in a spec without loading
it; ``core/physics_models.py`` re-exports them.
"""

from __future__ import annotations

import enum


class FrictionModel(enum.StrEnum):
    """Selects which Darcy-Weisbach friction-factor correlation to use."""

    HAALAND = "haaland"
    """Haaland (1983) explicit approximation (docs/SOURCES.md#haaland1983).
    Default; the discretized wellbore models are pinned to this variant."""

    SWAMEE_JAIN = "swamee-jain"
    """Swamee-Jain (1976) explicit approximation (docs/SOURCES.md#swameejain1976) — see
    fluid_utils.friction_factor_darcy's docstring for the "human review
    needed" caveat."""


class HeatTransferModel(enum.StrEnum):
    """Selects which wellbore radial heat-loss correlation to use."""

    ZHANG_2011 = "zhang-2011"
    """
    Zhang et al. (2011) transient conductive heat-loss correlation
    (dimensionless-time beta). Default.

    See docs/SOURCES.md#zhang2011 and fluid_utils.heat_loss_zhang_2011.
    """

    NONE = "none"
    """Perfectly insulated wellbore — zero heat loss. Matches the
    simplification used by LumpedInjectionWell / LumpedProductionWell."""
