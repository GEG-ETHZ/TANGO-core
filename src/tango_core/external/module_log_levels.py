# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How much each module logs, as TANGO was asked, independently of TANGO's own log level.

``tango_core run --module-log-level raft=DEBUG`` asks for it (``request_module_log_levels``); the
wrapper that reaches a module reads it (``requested_module_log_level``) and passes it on: to the
in-process adapter, which holds it around each call, or to the REST client, which sends it with
the session it opens. Like Python's own logging configuration, the request holds for the whole
process. A module TANGO was not asked about logs at the in-process adapter's default, or at its
server's own level.
"""

from __future__ import annotations

from collections.abc import Mapping
from importlib.metadata import entry_points
from types import MappingProxyType

from tango_core.core.errors import ConfigError
from tango_module_sdk.contract.envelope import LogLevel
from tango_module_sdk.modules import MODULE_ENTRY_POINT_GROUP

requested_levels: Mapping[str, LogLevel] = MappingProxyType({})
"""The level asked for each module, by its registered name; replaced whole, never changed in place."""


def request_module_log_levels(levels: Mapping[str, LogLevel]) -> None:
    """Ask each module named in ``levels`` to log at its level, replacing any earlier request.

    Raises:
        ConfigError: A name is not that of an installed module.
    """
    global requested_levels  # noqa: PLW0603 -- process-wide, as logging's own configuration is
    installed = entry_points(group=MODULE_ENTRY_POINT_GROUP).names
    unknown = sorted(set(levels) - set(installed))
    if unknown:
        raise ConfigError(
            f"No installed module is named {', '.join(map(repr, unknown))}; the installed modules are "
            f"{sorted(installed)}.",
        )
    requested_levels = MappingProxyType(dict(levels))


def requested_module_log_level(module_name: str) -> LogLevel | None:
    """Return the level asked for the module registered as ``module_name``; ``None`` if none was."""
    return requested_levels.get(module_name)
