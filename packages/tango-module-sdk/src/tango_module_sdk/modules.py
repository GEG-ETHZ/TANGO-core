# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A module's entry: how a module package tells TANGO what it is and how to build its model.

A module package registers one entry under the entry-point group ``MODULE_ENTRY_POINT_GROUP``
in its ``pyproject.toml``, naming a ``SubsurfaceLoopModule`` or a ``SurfacePlantModule``::

    [project.entry-points."tango.modules"]
    revorc = "tango_revorc_server.module:REVORC"

TANGO finds the entry by the name a config gives (``revorc``) and checks that its type is the
kind the config plugs it into; the kind is the entry's type, never a string. The entry's
``create`` builds the model from the module's own configuration, a file or a folder as the
module documents it. The same model then runs in TANGO's process or behind the SDK's server.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from tango_module_sdk.contract.envelope import ContractSpec
from tango_module_sdk.contract.subsurface_loop import (
    SUBSURFACE_LOOP,
    LoopGeometry,
    LoopSettings,
    LoopTrialInputs,
    LoopTrialResult,
)
from tango_module_sdk.contract.surface_plant import (
    SURFACE_PLANT,
    OperatingPoints,
    PlantResults,
    PlantSettings,
    PlantSetup,
)
from tango_module_sdk.sessions import RepeatableModel, StatelessModel

MODULE_ENTRY_POINT_GROUP = "tango.modules"
"""The entry-point group under which a module package registers its entry."""

SurfacePlantModel = StatelessModel[PlantSetup, PlantSettings, OperatingPoints, PlantResults]
"""What a surface-plant module implements: ``describe`` and ``evaluate``, with the contract's messages."""
SubsurfaceLoopModel = RepeatableModel[LoopGeometry, LoopSettings, LoopTrialInputs, LoopTrialResult]
"""What a subsurface-loop module implements: ``describe``, ``start``, ``trial`` and ``commit``."""


@dataclass(frozen=True)
class SubsurfaceLoopModule:
    """A subsurface-loop module's entry."""

    contract: ClassVar[ContractSpec] = SUBSURFACE_LOOP
    """The contract every subsurface-loop module implements."""

    name: str
    """The model's name in TANGO's messages, for example ``"RAFT"``."""
    create: Callable[[Path], SubsurfaceLoopModel]
    """Build the model from the module's own configuration (a file or a folder)."""


@dataclass(frozen=True)
class SurfacePlantModule:
    """A surface-plant module's entry."""

    contract: ClassVar[ContractSpec] = SURFACE_PLANT
    """The contract every surface-plant module implements."""

    name: str
    """The model's name in TANGO's messages, for example ``"RevORC"``."""
    create: Callable[[Path], SurfacePlantModel]
    """Build the model from the module's own configuration (a file or a folder)."""
