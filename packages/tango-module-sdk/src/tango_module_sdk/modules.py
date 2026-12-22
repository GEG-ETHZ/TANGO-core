# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A module's entry: how a module package tells TANGO what it is and how to build its model.

A module package registers one entry under the entry-point group ``MODULE_ENTRY_POINT_GROUP``
in its ``pyproject.toml``, naming a ``SubsurfaceLoopModule`` or a ``SurfacePlantModule``::

    [project.entry-points."tango.modules"]
    my_loop = "my_loop_module.module:MY_LOOP"

TANGO finds the entry by the name a config gives (``my_loop``) and checks that it speaks the
contract the config's component expects; the entry's type says the contract, never a string. The entry's
``create`` builds the model with the module's template folder; each session then names the
template to read from it (``tango_module_sdk.templates``). The same model runs in TANGO's
process or behind the SDK's server.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from tango_module_sdk.contract.envelope import ContractSpec
from tango_module_sdk.contract.subsurface_loop import (
    SUBSURFACE_LOOP,
    LoopSettings,
    LoopSetup,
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
SubsurfaceLoopModel = RepeatableModel[LoopSetup, LoopSettings, LoopTrialInputs, LoopTrialResult]
"""What a subsurface-loop module implements: ``describe``, ``start``, ``trial`` and ``commit``."""


@dataclass(frozen=True)
class SubsurfaceLoopModule:
    """A subsurface-loop module's entry."""

    contract: ClassVar[ContractSpec] = SUBSURFACE_LOOP
    """The contract every subsurface-loop module implements."""

    name: str
    """The model's name in TANGO's messages, for example ``"RAFT"``."""
    create: Callable[[Path], SubsurfaceLoopModel]
    """Build the model with the module's template folder, from which each session reads its template."""


@dataclass(frozen=True)
class SurfacePlantModule:
    """A surface-plant module's entry."""

    contract: ClassVar[ContractSpec] = SURFACE_PLANT
    """The contract every surface-plant module implements."""

    name: str
    """The model's name in TANGO's messages, for example ``"RevORC"``."""
    create: Callable[[Path], SurfacePlantModel]
    """Build the model with the module's template folder, from which each session reads its template."""
