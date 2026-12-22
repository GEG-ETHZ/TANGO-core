# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The modules file: how each external module runs, kept out of the scenario.

A scenario names a module (``module: my_loop``) and the module's template (``template:``). How the
module runs is the user's choice per run, given in the modules file
(``tango_core run --modules modules.yml``). Per module name, ``run`` picks one of three ways:

- ``in_process``: TANGO builds the module in its own process on ``template_dir``.
- ``start_server``: TANGO starts the module's server with ``command`` on ``port`` for the run, and
  stops it at the end. In the command, ``{template_dir}`` stands for ``template_dir`` and
  ``{port}`` for the port; each is replaced as a whole argument or inside one, and nothing else
  is expanded. A server may run in another environment or language, so the file holds a command
  to run, never Python code to import.
- ``running_server``: TANGO uses the server already running at ``url``, which reads its templates
  from the folder it was started on.

For example::

    my_loop:
      run: start_server
      template_dir: my_loop/templates
      command: [uv, run, my-loop-serve, --template-dir, "{template_dir}", --port, "{port}"]
      port: 8765

Paths are relative to the working directory, where the command runs too.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, RootModel, ValidationError

from tango_core.core.errors import ConfigError

TEMPLATE_DIR_PLACEHOLDER = "{template_dir}"
"""Stands for the module's template folder in a server's command."""
PORT_PLACEHOLDER = "{port}"
"""Stands for the server's port in its command."""
LOCALHOST = "127.0.0.1"
"""Where the servers TANGO starts listen: this machine only."""


class RunMode(StrEnum):
    """How TANGO runs a module."""

    IN_PROCESS = "in_process"
    """In TANGO's process, through the contract's in-process adapter."""
    START_SERVER = "start_server"
    """On a server TANGO starts for the run, over HTTP."""
    RUNNING_SERVER = "running_server"
    """On a server already running, over HTTP."""


class InProcessModule(BaseModel):
    """A module TANGO builds in its own process."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run: Literal[RunMode.IN_PROCESS]
    """``in_process``."""
    template_dir: Path
    """The module's template folder, which its sessions name templates in."""


class ServerToStart(BaseModel):
    """A module whose server TANGO starts for the run: its command, port and template folder."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run: Literal[RunMode.START_SERVER]
    """``start_server``."""
    template_dir: Path
    """The module's template folder, which the command passes to the server."""
    command: tuple[str, ...] = Field(min_length=1)
    """The program and its arguments, with ``{template_dir}`` and ``{port}`` where they go."""
    port: int = Field(ge=1, le=65535)
    """The port the server listens on, on this machine."""

    @property
    def url(self) -> str:
        """The server's base URL."""
        return f"http://{LOCALHOST}:{self.port}"

    def arguments(self) -> list[str]:
        """Return the command with the template folder and the port in place of their placeholders."""
        values = {TEMPLATE_DIR_PLACEHOLDER: str(self.template_dir), PORT_PLACEHOLDER: str(self.port)}
        arguments = list(self.command)
        for placeholder, value in values.items():
            arguments = [argument.replace(placeholder, value) for argument in arguments]
        return arguments


class RunningServer(BaseModel):
    """A module on a server already running."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run: Literal[RunMode.RUNNING_SERVER]
    """``running_server``."""
    url: str = Field(min_length=1)
    """The server's base URL."""


ModuleRun = Annotated[InProcessModule | ServerToStart | RunningServer, Field(discriminator="run")]
"""How one module runs, told apart by ``run``."""


class ModulesFile(RootModel[dict[str, ModuleRun]]):
    """The modules file: each module's name -> how it runs."""

    @classmethod
    def from_file(cls, path: Path) -> ModulesFile:
        """Read the modules file at ``path``.

        Raises:
            ConfigError: The file is missing, is not YAML, or does not say how modules run.
        """
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            return cls.model_validate(data)
        except OSError as exc:
            raise ConfigError(f"Modules file {str(path)!r} cannot be read: {exc}") from exc
        except (yaml.YAMLError, ValidationError) as exc:
            raise ConfigError(f"Modules file {str(path)!r} is not a modules file: {exc}") from exc

    def run_of(self, module_name: str) -> ModuleRun:
        """Return how ``module_name`` runs.

        Raises:
            ConfigError: The file does not name the module.
        """
        run = self.root.get(module_name)
        if run is None:
            raise ConfigError(
                f"The modules file does not say how module {module_name!r} runs; it names {sorted(self.root)}.",
            )
        return run
