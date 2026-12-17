# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The modules a run uses: the modules file in force, and the servers TANGO starts from it.

``using_modules`` puts a modules file (``tango_core.external.modules_file``) in force for a run;
``modules_in_use`` tells a component how its module runs. A ``start_server`` module's server
starts when the first component asks for it, is shared by every component that uses the module,
and stops when the run ends, however it ends. Its output goes to a log file whose path TANGO logs.
"""

from __future__ import annotations

import http.client
import logging
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Generator
from contextlib import contextmanager
from http import HTTPStatus
from pathlib import Path
from typing import IO

from tango_core.core.errors import ConfigError
from tango_core.external.modules_file import LOCALHOST, ModuleRun, ModulesFile, ServerToStart
from tango_module_sdk.contract.routes import INFO

SERVER_START_SECONDS = 120.0
"""How long a server may take to answer after it starts (RAFT's import alone takes seconds)."""
STOP_SECONDS = 10.0
"""How long a server may take to stop before it is killed."""
POLL_SECONDS = 0.25
"""How often to ask a starting server whether it answers."""
LOG_TAIL_CHARACTERS = 2000
"""How much of a failed server's log an error quotes."""


class StartedServer:
    """A module's server TANGO started: how it was started, its process and its log."""

    def __init__(self, server: ServerToStart, process: subprocess.Popen[bytes], log_path: Path) -> None:
        """Keep the server's entry, its process and its log."""
        self.server = server
        self.process = process
        self.log_path = log_path

    def stop(self) -> None:
        """Stop the server if it still runs: terminate it, and kill it after ``STOP_SECONDS``."""
        if self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=STOP_SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


class ModulesInUse:
    """The modules file of one run, and the servers started from it, stopped by ``close``."""

    def __init__(self, modules: ModulesFile, log_dir: Path) -> None:
        """Start nothing yet; write each server's output into ``log_dir``."""
        self.modules = modules
        self.log_dir = log_dir
        self.started: dict[str, StartedServer] = {}

    def run_of(self, module_name: str) -> ModuleRun:
        """Return how ``module_name`` runs.

        Raises:
            ConfigError: The modules file does not name the module.
        """
        return self.modules.run_of(module_name)

    def server_url(self, module_name: str, server: ServerToStart) -> str:
        """Return the URL of ``module_name``'s server, starting it from ``server`` on first use.

        Raises:
            ConfigError: The port is taken, or the server does not answer in time.
        """
        if module_name not in self.started:
            self.start(module_name, server)
        return server.url

    def start(self, module_name: str, server: ServerToStart) -> StartedServer:
        """Start ``module_name``'s server, wait until it answers, and keep it for ``close`` to stop.

        Raises:
            ConfigError: The port is taken, or the server stops or does not answer in time.
        """
        if port_in_use(server.port):
            raise ConfigError(
                f"Port {server.port} for module {module_name!r} is already in use; stop what listens "
                "there, or give the module another port in the modules file.",
            )
        log_path = self.log_dir / f"{module_name}.log"
        arguments = server.arguments()
        logging.getLogger(__name__).info(
            "Starting module %r's server at %s: %s (output in %s)",
            module_name,
            server.url,
            " ".join(arguments),
            log_path,
        )
        with log_path.open("wb") as log:
            process = start_process(arguments, log, module_name)
        started = StartedServer(server, process, log_path)
        try:
            wait_until_answering(started, module_name)
        except BaseException:
            # Also on Ctrl-C: the server is not yet in ``self.started``, so ``close`` would not stop it.
            started.stop()
            raise
        self.started[module_name] = started
        return started

    def close(self) -> None:
        """Stop every server started for this run."""
        for started in self.started.values():
            started.stop()
        self.started.clear()


def start_process(arguments: list[str], log: IO[bytes], module_name: str) -> subprocess.Popen[bytes]:
    """Start ``arguments`` with its output in ``log``.

    Raises:
        ConfigError: The program cannot be started.
    """
    try:
        return subprocess.Popen(arguments, stdout=log, stderr=subprocess.STDOUT)  # the user's own command
    except OSError as exc:
        raise ConfigError(
            f"Module {module_name!r}'s server command {arguments!r} cannot start: {exc}",
        ) from exc


def port_in_use(port: int) -> bool:
    """Return whether something already listens on ``port`` on this machine."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((LOCALHOST, port)) == 0


def answers(url: str) -> bool:
    """Return whether the server at ``url`` answers its info route."""
    try:
        # http on localhost
        with urllib.request.urlopen(f"{url}{INFO.path}", timeout=POLL_SECONDS) as response:
            return bool(response.status == HTTPStatus.OK)
    except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError):
        # A server still starting may refuse, drop, or garble the request: not an answer yet.
        return False


def wait_until_answering(started: StartedServer, module_name: str) -> None:
    """Wait until ``started`` answers, for up to ``SERVER_START_SECONDS``.

    Raises:
        ConfigError: The server stopped, or did not answer in time; with the end of its log.
    """
    deadline = time.monotonic() + SERVER_START_SECONDS
    while time.monotonic() < deadline:
        if started.process.poll() is not None:
            raise ConfigError(
                f"Module {module_name!r}'s server stopped with exit code {started.process.returncode} "
                f"before answering. The end of its log ({started.log_path}):\n{log_tail(started.log_path)}",
            )
        if answers(started.server.url):
            return
        time.sleep(POLL_SECONDS)
    raise ConfigError(
        f"Module {module_name!r}'s server did not answer at {started.server.url} within "
        f"{SERVER_START_SECONDS:g} s. The end of its log ({started.log_path}):\n{log_tail(started.log_path)}",
    )


def log_tail(path: Path) -> str:
    """Return the last ``LOG_TAIL_CHARACTERS`` of the log at ``path``."""
    return path.read_text(encoding="utf-8", errors="replace")[-LOG_TAIL_CHARACTERS:]


current_modules: ModulesInUse | None = None
"""The modules of the run in progress (``using_modules``); ``None`` outside one."""


@contextmanager
def using_modules(modules: ModulesFile | None) -> Generator[None]:
    """Put ``modules`` in force for a run; stop every server started from it at the end.

    With ``modules`` ``None``, a component that uses an external module is refused.
    """
    global current_modules  # one run per process, as the module log levels
    if modules is None:
        yield
        return
    in_use = ModulesInUse(modules, Path(tempfile.mkdtemp(prefix="tango_module_servers_")))
    current_modules = in_use
    try:
        yield
    finally:
        current_modules = None
        in_use.close()


def modules_in_use(module_name: str) -> ModulesInUse:
    """Return the modules of the run in progress, which ``module_name`` needs.

    Raises:
        ConfigError: No modules file is in force.
    """
    if current_modules is None:
        raise ConfigError(
            f"The config uses module {module_name!r}; say how it runs in a modules file, given with "
            "--modules (modules/modules.yml in a source checkout).",
        )
    return current_modules
