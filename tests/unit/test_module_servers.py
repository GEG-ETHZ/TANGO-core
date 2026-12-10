# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO starts a module's server from the modules file for a run, and stops it when the run ends.

The server is ``serve_stand_in_loop.py``, the stand-in loop on the SDK's server, started as its
own process exactly as a module's server would be.
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from external_model_examples import example_config

from tango_core.cli import _build_parser
from tango_core.components.well.grouped_subsurface import ExternalLoopSubsurface
from tango_core.core.errors import ConfigError
from tango_core.external import module_servers
from tango_core.external.loop_connection import Connection
from tango_core.external.module_servers import (
    PORT_PLACEHOLDER,
    TEMPLATE_DIR_PLACEHOLDER,
    ModuleServer,
    ModulesFile,
    serving_modules,
)
from tango_core.workflows.workflow import Workflow

SERVE_STAND_IN = Path(__file__).resolve().parents[1] / "serve_stand_in_loop.py"
"""The stand-in loop's server script."""
STAND_IN = "stand_in"
"""The stand-in loop's name in the modules file and the config."""


def free_port() -> int:
    """Return a port nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((module_servers.LOCALHOST, 0))
        port: int = probe.getsockname()[1]
        return port


def stand_in_server(port: int) -> ModuleServer:
    """Return how to start the stand-in loop's server on ``port``."""
    return ModuleServer(
        command=(
            sys.executable,
            str(SERVE_STAND_IN),
            "--template-dir",
            TEMPLATE_DIR_PLACEHOLDER,
            "--port",
            PORT_PLACEHOLDER,
        ),
        port=port,
    )


@pytest.fixture
def modules() -> ModulesFile:
    """A modules file that starts the stand-in loop's server on a free port."""
    return ModulesFile({STAND_IN: stand_in_server(free_port())})


@pytest.fixture
def module_config(tmp_path: Path) -> Path:
    """A template for the stand-in loop, whose server only checks that the template folder exists."""
    path = tmp_path / "stand_in.yaml"
    path.write_text("stand-in loop: nothing to read\n", encoding="utf-8")
    return path


@pytest.fixture
def server_packages() -> None:
    """Skip a test whose server starts, where the SDK's server or the connector is not installed."""
    pytest.importorskip("uvicorn", reason="the module SDK's server extra is not installed")
    pytest.importorskip("tango_universal_connector.client", reason="the connector package is not installed")


@pytest.fixture
def no_run_in_progress() -> Iterator[None]:
    """Fail a test that leaves servers registered for a run."""
    yield
    assert module_servers.current_servers is None


def stand_in_over_rest(module_config: Path) -> dict[str, Any]:
    """Return the example config with its loop on the stand-in module's server, which TANGO starts."""
    config = example_config()
    config["sim_config"]["num_tsteps"] = 1
    loop = config["components"]["grouped_subsurface"]
    loop.update(module=STAND_IN, connection=Connection.REST.value, module_config=str(module_config))
    return config


def test_the_command_gets_the_template_folder_and_the_port() -> None:
    """Each placeholder is replaced, as a whole argument or inside one; nothing else changes."""
    server = ModuleServer(command=("serve", "--template-dir={template_dir}", "{port}", "{other}"), port=8765)

    assert server.arguments(Path("templates")) == ["serve", "--template-dir=templates", "8765", "{other}"]
    assert server.url == "http://127.0.0.1:8765"


def test_a_modules_file_is_read_from_yaml(tmp_path: Path) -> None:
    """A modules file names each module's command and port."""
    path = tmp_path / "modules.yml"
    path.write_text(
        yaml.safe_dump({"raft": {"command": ["tango-raft-serve"], "port": 8765}}),
        encoding="utf-8",
    )

    assert ModulesFile.from_file(path).root == {
        "raft": ModuleServer(command=("tango-raft-serve",), port=8765),
    }


@pytest.mark.parametrize(
    "content",
    [
        {"raft": {"command": [], "port": 8765}},
        {"raft": {"command": ["serve"], "port": 0}},
        {"raft": {"command": ["serve"], "port": 8765, "env": "x"}},
        ["raft"],
    ],
    ids=["no-command", "no-port", "unknown-key", "not-a-mapping"],
)
def test_a_file_that_does_not_describe_servers_is_refused(tmp_path: Path, content: object) -> None:
    """A command without a program, a port out of range, an unknown key, or no mapping is a ConfigError."""
    path = tmp_path / "modules.yml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")

    with pytest.raises(ConfigError, match="is not a modules file"):
        ModulesFile.from_file(path)


def test_a_missing_modules_file_is_refused(tmp_path: Path) -> None:
    """A modules file that is not there is a ConfigError naming it."""
    with pytest.raises(ConfigError, match="missing.yml"):
        ModulesFile.from_file(tmp_path / "missing.yml")


@pytest.mark.usefixtures("server_packages", "no_run_in_progress")
def test_a_run_starts_the_modules_server_and_stops_it_at_the_end(
    modules: ModulesFile,
    module_config: Path,
) -> None:
    """A loop over REST without a url gets the server started from the modules file, for the run only."""
    with serving_modules(modules):
        servers = module_servers.current_servers
        assert servers is not None
        workflow = Workflow(stand_in_over_rest(module_config))
        workflow.run()
        loop = workflow._orchestrator.components["grouped_subsurface"]  # noqa: SLF001
        assert isinstance(loop, ExternalLoopSubsurface)
        assert loop.loop_model.remote_url() == modules.root[STAND_IN].url
        assert len(loop.loop_model.history.T_outlet) == 1
        process = servers.started[STAND_IN].process

    assert process.poll() is not None, "the server still runs after the run ended"


@pytest.mark.usefixtures("no_run_in_progress")
def test_without_a_modules_file_a_server_to_start_is_refused(module_config: Path) -> None:
    """Over REST without a url, the run needs a modules file, and says so."""
    with serving_modules(None), pytest.raises(ConfigError, match="--modules"):
        Workflow(stand_in_over_rest(module_config))


@pytest.mark.usefixtures("no_run_in_progress")
def test_a_module_the_modules_file_does_not_name_is_refused(module_config: Path) -> None:
    """A module without a server in the modules file is a ConfigError listing those it has."""
    with (
        serving_modules(ModulesFile({})),
        pytest.raises(ConfigError, match="no server for module 'stand_in'"),
    ):
        Workflow(stand_in_over_rest(module_config))


@pytest.mark.usefixtures("server_packages", "no_run_in_progress")
def test_a_server_that_stops_before_answering_is_refused_with_its_log(
    modules: ModulesFile,
    tmp_path: Path,
) -> None:
    """A server that exits (here: its template folder is missing) is a ConfigError quoting the end of its log."""
    with (
        serving_modules(modules),
        pytest.raises(ConfigError, match=r"(?s)stopped with exit code 3.*not found"),
    ):
        Workflow(stand_in_over_rest(tmp_path / "missing" / "stand_in.yaml"))


@pytest.mark.usefixtures("no_run_in_progress")
def test_a_port_in_use_is_refused(modules: ModulesFile, module_config: Path) -> None:
    """A port something else listens on is a ConfigError naming it; TANGO starts nothing there."""
    port = modules.root[STAND_IN].port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((module_servers.LOCALHOST, port))
        listener.listen()
        with serving_modules(modules), pytest.raises(ConfigError, match=f"Port {port}"):
            Workflow(stand_in_over_rest(module_config))


def test_run_takes_a_modules_file() -> None:
    """``--modules FILE`` parses to a Path; without it there is none."""
    given = _build_parser().parse_args(["run", "f.yml", "--no-save", "--modules", "m.yml"])
    assert given.modules == Path("m.yml")
    assert _build_parser().parse_args(["run", "f.yml", "--no-save"]).modules is None
