# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How TANGO reaches a subsurface-loop module: in its own process, or over REST.

The config names the module by the name its package registers (``module: raft``), the module's
own config file (``module_config``), and the connection (``connection: in_process`` or ``rest``).
Either way the module is reached through the same port (``LoopModelBackend``), so the rest of
tango-core never knows which connection a module uses:

- ``in_process``: TANGO finds the module through its entry point (``load_module``) and calls it
  through the loop's in-process adapter (``InProcessLoopBackend``), on the module's template folder.
- ``rest``: TANGO calls the module's server through the REST client of the TANGO universal
  connector (package ``tango-universal-connector``). The server reads the template from the
  template folder it was started with.

Each module logs at the level TANGO was asked for it (``module_log_levels``), apart from TANGO's own.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from tango_core.core.errors import ConfigError
from tango_core.external.in_process import DEFAULT_MODULE_LOG_LEVEL, InProcessLoopBackend
from tango_core.external.loop_wrapper import LoopModelBackend
from tango_core.external.module_log_levels import requested_module_log_level
from tango_core.external.modules import load_module
from tango_module_sdk.modules import SubsurfaceLoopModule


class Connection(StrEnum):
    """How TANGO reaches a module."""

    IN_PROCESS = "in_process"
    """In TANGO's process, through the kind's in-process adapter."""
    REST = "rest"
    """On the module's server, over HTTP, through the REST client."""


def in_process_loop_backend(module_name: str, template_dir: Path) -> LoopModelBackend:
    """Return the loop module registered as ``module_name``, in this process, on its template folder ``template_dir``.

    Raises:
        ConfigError: No installed module of the loop's kind has that name, or the module refuses
            ``template_dir``.
    """
    module = load_module(module_name, SubsurfaceLoopModule)
    level = requested_module_log_level(module_name)
    return InProcessLoopBackend.from_module(
        module,
        template_dir,
        DEFAULT_MODULE_LOG_LEVEL if level is None else level,
    )


def rest_loop_backend(module_name: str, url: str) -> LoopModelBackend:
    """Return the REST client of the loop module registered as ``module_name``, on its server at ``url``.

    Raises:
        ConfigError: The connector package is not installed.
    """
    try:
        from tango_universal_connector.client import connect  # noqa: PLC0415 -- optional package
    except ImportError as exc:
        raise ConfigError(
            f"Reaching module {module_name!r} over REST needs the tango-universal-connector package, "
            f"which is not installed here ({exc}).",
        ) from exc
    backend: LoopModelBackend = connect(url, requested_module_log_level(module_name))
    return backend
