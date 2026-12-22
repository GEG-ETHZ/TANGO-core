# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How much each module logs, as TANGO was asked, independently of TANGO's own log level.

``tango_core run --module-log-level my_loop=DEBUG`` asks for it (``request_module_log_levels``); the
wrapper that reaches a module reads it (``requested_module_log_level``) and passes it on: to the
in-process adapter, which holds it around each call, or to the REST client, which sends it with
the session it opens. Like Python's own logging configuration, the request holds for the whole
process. A module TANGO was not asked about logs at the in-process adapter's default, or at its
server's own level.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from importlib.metadata import entry_points
from types import MappingProxyType

from tango_core.core.errors import ConfigError
from tango_module_sdk.contract.envelope import LogLevel
from tango_module_sdk.modules import MODULE_ENTRY_POINT_GROUP

requested_levels: Mapping[str, LogLevel] = MappingProxyType({})
"""The level asked for each module, by its registered name; replaced whole, never changed in place."""


def request_module_log_levels(levels: Mapping[str, LogLevel], in_modules_file: Collection[str] = ()) -> None:
    """Ask each module named in ``levels`` to log at its level, replacing any earlier request.

    Args:
        levels: The level asked for each module, by name.
        in_modules_file: The modules the run's modules file names. A module run on a server need
            not be installed in TANGO's environment, so these names are known too.

    Raises:
        ConfigError: A name is neither that of an installed module nor one the modules file names.
    """
    global requested_levels  # process-wide, as logging's own configuration is
    known = set(entry_points(group=MODULE_ENTRY_POINT_GROUP).names) | set(in_modules_file)
    unknown = sorted(set(levels) - known)
    if unknown:
        raise ConfigError(
            f"No installed module and no module in the modules file is named {', '.join(map(repr, unknown))}; "
            f"the modules known are {sorted(known)}.",
        )
    requested_levels = MappingProxyType(dict(levels))


def requested_module_log_level(module_name: str) -> LogLevel | None:
    """Return the level asked for the module registered as ``module_name``; ``None`` if none was."""
    return requested_levels.get(module_name)
