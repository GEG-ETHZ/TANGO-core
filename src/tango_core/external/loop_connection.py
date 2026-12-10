# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""How TANGO reaches a subsurface-loop module: in its own process, or over REST.

The scenario names the module by the name its package registers (``module: raft``) and its
template; the modules file in force (``tango_core.external.module_servers.using_modules``) says
how it runs. Either way the module is reached through the same port (``LoopModelBackend``), so
the rest of tango-core never knows how a module runs:

- ``in_process``: TANGO finds the module through its entry point (``load_module``) and calls it
  through the loop's in-process adapter (``InProcessLoopBackend``), on its template folder.
- ``start_server`` and ``running_server``: TANGO calls the module's server through the REST
  client of the TANGO universal connector (package ``tango-universal-connector``). The server
  reads the template from the folder it was started on.

Each module logs at the level TANGO was asked for it (``module_log_levels``), apart from TANGO's own.
"""

from __future__ import annotations

from pathlib import Path

from tango_core.core.errors import ConfigError
from tango_core.external.in_process import DEFAULT_MODULE_LOG_LEVEL, InProcessLoopBackend
from tango_core.external.loop_wrapper import LoopModelBackend
from tango_core.external.module_log_levels import requested_module_log_level
from tango_core.external.module_servers import modules_in_use
from tango_core.external.modules import load_module
from tango_core.external.modules_file import InProcessModule, RunningServer, ServerToStart
from tango_module_sdk.modules import SubsurfaceLoopModule


def loop_backend(module_name: str) -> tuple[LoopModelBackend, str | None]:
    """Return the backend that reaches loop module ``module_name`` as the modules file says, and its URL.

    The URL is the module's server's, or ``None`` in process.

    Raises:
        ConfigError: No modules file is in force or it does not name the module, the module
            cannot be reached, or its server cannot be started.
    """
    in_use = modules_in_use(module_name)
    match in_use.run_of(module_name):
        case InProcessModule(template_dir=template_dir):
            return in_process_loop_backend(module_name, template_dir), None
        case ServerToStart() as server:
            url = in_use.server_url(module_name, server)
            return rest_loop_backend(module_name, url), url
        case RunningServer(url=url):
            return rest_loop_backend(module_name, url), url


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
