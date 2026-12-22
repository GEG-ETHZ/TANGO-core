# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Finding an installed module by the name a config gives it.

A module's package registers its entry (``SubsurfaceLoopModule`` or ``SurfacePlantModule``) under
the ``tango.modules`` entry-point group (``MODULE_ENTRY_POINT_GROUP``), so installing the package
is all it takes for TANGO to find it; tango-core names no module. ``load_module`` checks the entry
speaks the contract the config's component expects before anything is built.
"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import TypeVar

from tango_core.core.errors import ConfigError
from tango_module_sdk.modules import MODULE_ENTRY_POINT_GROUP, SubsurfaceLoopModule, SurfacePlantModule

ModuleT = TypeVar("ModuleT", SubsurfaceLoopModule, SurfacePlantModule)

MODULE_ENTRY_TYPES = (SubsurfaceLoopModule, SurfacePlantModule)
"""The types of module entry a package can register, one per contract."""


def load_module(name: str, entry_type: type[ModuleT]) -> ModuleT:
    """Return the entry of the installed module registered as ``name``, which must be an ``entry_type``.

    Raises:
        ConfigError: No module, or more than one, is registered as ``name``; its entry point
            names a package or an attribute that cannot be imported, or no module entry; or the
            module speaks another contract. Any other error raised while the module's package is
            imported propagates unchanged.
    """
    installed = entry_points(group=MODULE_ENTRY_POINT_GROUP)
    matches = installed.select(name=name)
    if not matches:
        raise ConfigError(
            f"No installed module is named {name!r}; the installed modules are {sorted(installed.names)}. "
            "Install the package that registers it under the tango.modules entry-point group.",
        )
    if len(matches) > 1:
        raise ConfigError(
            f"{len(matches)} installed packages register a module named {name!r}: "
            f"{sorted(entry_point.value for entry_point in matches)}; uninstall all but one.",
        )
    (entry_point,) = matches
    try:
        module: object = entry_point.load()
    except (ImportError, AttributeError) as error:
        raise ConfigError(f"Module {name!r} cannot be loaded from {entry_point.value!r}: {error}") from error
    if not isinstance(module, MODULE_ENTRY_TYPES):
        raise ConfigError(
            f"The entry point {name!r} names {entry_point.value!r}, a {type(module).__name__}, not a "
            f"module entry ({' or '.join(known.__name__ for known in MODULE_ENTRY_TYPES)}).",
        )
    if not isinstance(module, entry_type):
        raise ConfigError(
            f"Module {name!r} speaks the {module.contract.name!r} contract, where the "
            f"{entry_type.contract.name!r} contract is expected.",
        )
    return module
