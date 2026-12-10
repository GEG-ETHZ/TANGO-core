# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Starting a module's server for a run: the modules file, and the servers started from it.

A component that reaches its module over REST (``connection: rest``) either names a running
server (``url``), or leaves ``url`` out and lets TANGO start the server from the modules file
(``tango_core run --modules modules.yml``). The modules file gives, per module name, the command
that starts its server and the port it listens on. A server may run in another environment or
language, so the file holds a command to run, never Python code to import::

    raft:
      command: [uv, run, tango-raft-serve, --template-dir, "{template_dir}", --port, "{port}"]
      port: 8765

In the command, ``{template_dir}`` stands for the module's template folder and ``{port}``
for the port; each is replaced as a whole argument or inside one, and nothing else is expanded.
A server starts when the first component asks for it, is shared by every component that asks for
the same module and template folder, and stops when the run ends, however it ends. Its output goes to a
log file whose path TANGO logs.
"""

from __future__ import annotations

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

import yaml
from pydantic import BaseModel, ConfigDict, Field, RootModel, ValidationError

from tango_core.core.errors import ConfigError
from tango_module_sdk.contract.routes import INFO

TEMPLATE_DIR_PLACEHOLDER = "{template_dir}"
"""Stands for the module's template folder in a server's command."""
PORT_PLACEHOLDER = "{port}"
"""Stands for the server's port in its command."""
LOCALHOST = "127.0.0.1"
"""Where the servers TANGO starts listen: this machine only."""
SERVER_START_SECONDS = 120.0
"""How long a server may take to answer after it starts (RAFT's import alone takes seconds)."""
STOP_SECONDS = 10.0
"""How long a server may take to stop before it is killed."""
POLL_SECONDS = 0.25
"""How often to ask a starting server whether it answers."""
LOG_TAIL_CHARACTERS = 2000
"""How much of a failed server's log an error quotes."""


class ModuleServer(BaseModel):
    """How to start one module's server: its command and the port it listens on."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    command: tuple[str, ...] = Field(min_length=1)
    """The program and its arguments, with ``{template_dir}`` and ``{port}`` where they go."""
    port: int = Field(ge=1, le=65535)
    """The port the server listens on, on this machine."""

    @property
    def url(self) -> str:
        """The server's base URL."""
        return f"http://{LOCALHOST}:{self.port}"

    def arguments(self, template_dir: Path) -> list[str]:
        """Return the command with ``template_dir`` and the port in place of their placeholders."""
        values = {TEMPLATE_DIR_PLACEHOLDER: str(template_dir), PORT_PLACEHOLDER: str(self.port)}
        arguments = list(self.command)
        for placeholder, value in values.items():
            arguments = [argument.replace(placeholder, value) for argument in arguments]
        return arguments


class ModulesFile(RootModel[dict[str, ModuleServer]]):
    """The modules file: each module's name -> how to start its server."""

    @classmethod
    def from_file(cls, path: Path) -> ModulesFile:
        """Read the modules file at ``path``.

        Raises:
            ConfigError: The file is missing, is not YAML, or does not describe servers.
        """
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            return cls.model_validate(data)
        except OSError as exc:
            raise ConfigError(f"Modules file {str(path)!r} cannot be read: {exc}") from exc
        except (yaml.YAMLError, ValidationError) as exc:
            raise ConfigError(f"Modules file {str(path)!r} is not a modules file: {exc}") from exc


class StartedServer:
    """A module's server TANGO started, and what it was started for."""

    def __init__(
        self,
        server: ModuleServer,
        template_dir: Path,
        process: subprocess.Popen[bytes],
        log_path: Path,
    ):
        """Keep the server's description, its template folder, its process and its log."""
        self.server = server
        self.template_dir = template_dir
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


class ModuleServers:
    """The servers of one run: started from the modules file as components ask, stopped by ``close``."""

    def __init__(self, modules: ModulesFile, log_dir: Path) -> None:
        """Start nothing yet; write each server's output into ``log_dir``."""
        self.modules = modules
        self.log_dir = log_dir
        self.started: dict[str, StartedServer] = {}

    def url(self, module_name: str, template_dir: Path) -> str:
        """Return the URL of ``module_name``'s server on the template folder ``template_dir``, starting it on first use.

        Raises:
            ConfigError: The modules file has no server for the module, the module is asked for with
                two template folders, the port is taken, or the server does not answer in time.
        """
        started = self.started.get(module_name)
        if started is not None:
            if started.template_dir != template_dir:
                raise ConfigError(
                    f"Module {module_name!r} is asked for with {str(started.template_dir)!r} and "
                    f"{str(template_dir)!r}, but the modules file starts one server per module.",
                )
            return started.server.url
        server = self.modules.root.get(module_name)
        if server is None:
            raise ConfigError(
                f"The modules file has no server for module {module_name!r}; it has {sorted(self.modules.root)}.",
            )
        self.started[module_name] = self.start(module_name, server, template_dir)
        return server.url

    def start(self, module_name: str, server: ModuleServer, template_dir: Path) -> StartedServer:
        """Start ``module_name``'s server for ``template_dir`` and wait until it answers.

        Raises:
            ConfigError: The port is taken, or the server stops or does not answer in time.
        """
        if port_in_use(server.port):
            raise ConfigError(
                f"Port {server.port} for module {module_name!r} is already in use; stop what listens "
                "there, or give the module another port in the modules file.",
            )
        log_path = self.log_dir / f"{module_name}.log"
        arguments = server.arguments(template_dir)
        logging.getLogger(__name__).info(
            "Starting module %r's server at %s: %s (output in %s)",
            module_name,
            server.url,
            " ".join(arguments),
            log_path,
        )
        with log_path.open("wb") as log:
            process = start_process(arguments, log, module_name)
        started = StartedServer(server, template_dir, process, log_path)
        try:
            wait_until_answering(started, module_name)
        except ConfigError:
            started.stop()
            raise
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
        return subprocess.Popen(arguments, stdout=log, stderr=subprocess.STDOUT)  # noqa: S603 -- the user's own command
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
        with urllib.request.urlopen(f"{url}{INFO.path}", timeout=POLL_SECONDS) as response:  # noqa: S310 -- http on localhost
            return bool(response.status == HTTPStatus.OK)
    except (urllib.error.URLError, ConnectionError, TimeoutError):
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


current_servers: ModuleServers | None = None
"""The servers of the run in progress (``serving_modules``); ``None`` outside one."""


@contextmanager
def serving_modules(modules: ModulesFile | None) -> Generator[None]:
    """Let the components of a run start their modules' servers from ``modules``; stop them all at the end.

    With ``modules`` ``None``, a component that needs a server started is refused.
    """
    global current_servers  # noqa: PLW0603 -- one run per process, as the module log levels
    if modules is None:
        yield
        return
    servers = ModuleServers(modules, Path(tempfile.mkdtemp(prefix="tango_module_servers_")))
    current_servers = servers
    try:
        yield
    finally:
        current_servers = None
        servers.close()


def module_server_url(module_name: str, template_dir: Path) -> str:
    """Return the URL of ``module_name``'s server on the template folder ``template_dir``, started from the modules file.

    Raises:
        ConfigError: No modules file was given for this run, or the server cannot be started.
    """
    if current_servers is None:
        raise ConfigError(
            f"Module {module_name!r} is reached over REST without a url, so TANGO has to start its server: "
            "give a modules file (tango_core run --modules modules.yml), or the url of a running server.",
        )
    return current_servers.url(module_name, template_dir)
