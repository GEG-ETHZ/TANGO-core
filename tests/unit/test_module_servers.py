# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The modules file says how each module runs; TANGO starts a server it names for a run, and stops it.

The server is ``serve_stand_in_loop.py``, the stand-in loop on the SDK's server, started as its
own process exactly as a module's server would be.
"""

from __future__ import annotations

import http.client
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

import pytest
import yaml
from external_model_examples import example_config

from tango_core.cli import _build_parser
from tango_core.components.well.grouped_subsurface import ExternalLoopSubsurface
from tango_core.core.errors import ConfigError
from tango_core.external import module_servers
from tango_core.external.module_servers import ModulesInUse, using_modules
from tango_core.external.modules_file import (
    LOCALHOST,
    PORT_PLACEHOLDER,
    TEMPLATE_DIR_PLACEHOLDER,
    InProcessModule,
    ModulesFile,
    RunMode,
    RunningServer,
    ServerToStart,
)
from tango_core.workflows.workflow import Workflow

SERVE_STAND_IN = Path(__file__).resolve().parents[1] / "serve_stand_in_loop.py"
"""The stand-in loop's server script."""
STAND_IN = "stand_in"
"""The stand-in loop's name in the modules file and the config."""
STAND_IN_TEMPLATE = "stand_in.yaml"
"""The template the config names; the stand-in reads nothing from it."""


def free_port() -> int:
    """Return a port nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((LOCALHOST, 0))
        port: int = probe.getsockname()[1]
        return port


def stand_in_server(port: int, template_dir: Path) -> ServerToStart:
    """Return how to start the stand-in loop's server on ``port`` and ``template_dir``."""
    return ServerToStart(
        run=RunMode.START_SERVER,
        template_dir=template_dir,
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
def template_dir(tmp_path: Path) -> Path:
    """A template folder for the stand-in loop, whose server only checks that it exists."""
    folder = tmp_path / "templates"
    folder.mkdir()
    (folder / STAND_IN_TEMPLATE).write_text("stand-in loop: nothing to read\n", encoding="utf-8")
    return folder


@pytest.fixture
def server(template_dir: Path) -> ServerToStart:
    """How to start the stand-in loop's server on a free port."""
    return stand_in_server(free_port(), template_dir)


@pytest.fixture
def server_packages() -> None:
    """Skip a test whose server starts, where the SDK's server or the connector is not installed."""
    pytest.importorskip("uvicorn", reason="the module SDK's server extra is not installed")
    pytest.importorskip("tango_universal_connector.client", reason="the connector package is not installed")


@pytest.fixture
def no_run_in_progress() -> Iterator[None]:
    """Fail a test that leaves modules in force after its run."""
    yield
    assert module_servers.current_modules is None


def stand_in_config() -> dict[str, Any]:
    """Return the example config for one step, with its loop on the stand-in module.

    The stand-in reports no well profile, so the loop's friction is unknown and
    the run sizes no startup pump from it.
    """
    config = example_config()
    config["sim_config"]["num_tsteps"] = 1
    config["economic"]["startup_pump_sizing"] = "none"
    loop = config["components"]["grouped_subsurface"]
    loop.update(module=STAND_IN, template=STAND_IN_TEMPLATE)
    return config


def run_stand_in() -> ExternalLoopSubsurface:
    """Run the stand-in config with the modules in force and return its loop."""
    workflow = Workflow(stand_in_config())
    workflow.run()
    loop = workflow._orchestrator.components["grouped_subsurface"]
    assert isinstance(loop, ExternalLoopSubsurface)
    return loop


def test_the_command_gets_the_template_folder_and_the_port() -> None:
    """Each placeholder is replaced, as a whole argument or inside one; nothing else changes."""
    server = ServerToStart(
        run=RunMode.START_SERVER,
        template_dir=Path("templates"),
        command=("serve", "--template-dir={template_dir}", "{port}", "{other}"),
        port=8765,
    )

    assert server.arguments() == ["serve", "--template-dir=templates", "8765", "{other}"]
    assert server.url == "http://127.0.0.1:8765"


def test_a_modules_file_gives_each_module_one_way_to_run(tmp_path: Path) -> None:
    """``run`` tells the three ways apart, each with what it needs."""
    path = tmp_path / "modules.yml"
    path.write_text(
        yaml.safe_dump(
            {
                "raft": {"run": "in_process", "template_dir": "modules/raft/templates"},
                "revorc": {
                    "run": "start_server",
                    "template_dir": "templates",
                    "command": ["tango-revorc-serve"],
                    "port": 8766,
                },
                "remote": {"run": "running_server", "url": "http://127.0.0.1:9000"},
            },
        ),
        encoding="utf-8",
    )

    assert ModulesFile.from_file(path).root == {
        "raft": InProcessModule(run=RunMode.IN_PROCESS, template_dir=Path("modules/raft/templates")),
        "revorc": ServerToStart(
            run=RunMode.START_SERVER,
            template_dir=Path("templates"),
            command=("tango-revorc-serve",),
            port=8766,
        ),
        "remote": RunningServer(run=RunMode.RUNNING_SERVER, url="http://127.0.0.1:9000"),
    }


@pytest.mark.parametrize(
    "content",
    [
        {"raft": {"template_dir": "t"}},
        {"raft": {"run": "carrier_pigeon", "template_dir": "t"}},
        {"raft": {"run": "in_process"}},
        {"raft": {"run": "in_process", "template_dir": "t", "url": "http://127.0.0.1:1"}},
        {"raft": {"run": "start_server", "template_dir": "t", "command": [], "port": 8765}},
        {"raft": {"run": "start_server", "template_dir": "t", "command": ["serve"], "port": 0}},
        {"raft": {"run": "running_server"}},
        ["raft"],
    ],
    ids=[
        "no-run",
        "unknown-run",
        "no-template-dir",
        "url-in-process",
        "no-command",
        "no-port",
        "no-url",
        "not-a-mapping",
    ],
)
def test_a_file_that_does_not_say_how_modules_run_is_refused(tmp_path: Path, content: object) -> None:
    """A missing or unknown way to run, a missing or ignored setting, or no mapping is a ConfigError."""
    path = tmp_path / "modules.yml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")

    with pytest.raises(ConfigError, match="is not a modules file"):
        ModulesFile.from_file(path)


def test_a_missing_modules_file_is_refused(tmp_path: Path) -> None:
    """A modules file that is not there is a ConfigError naming it."""
    with pytest.raises(ConfigError, match="missing.yml"):
        ModulesFile.from_file(tmp_path / "missing.yml")


def test_the_checkouts_modules_file_runs_raft_in_process() -> None:
    """``modules/modules.yml`` reads, and runs RAFT in TANGO's process on its template folder."""
    root = Path(__file__).resolve().parents[2]

    run = ModulesFile.from_file(root / "modules" / "modules.yml").run_of("raft")

    assert run == InProcessModule(run=RunMode.IN_PROCESS, template_dir=Path("modules/raft/templates"))
    assert (root / run.template_dir).is_dir()


@pytest.mark.usefixtures("server_packages", "no_run_in_progress")
def test_a_server_to_start_runs_for_the_run_only(server: ServerToStart) -> None:
    """A ``start_server`` module's server starts when the loop needs it and stops when the run ends."""
    with using_modules(ModulesFile({STAND_IN: server})):
        in_use = module_servers.current_modules
        assert in_use is not None
        loop = run_stand_in()
        assert loop.loop_model.remote_url() == server.url
        assert len(loop.loop_model.history.T_outlet) == 1
        process = in_use.started[STAND_IN].process

    assert process.poll() is not None, "the server still runs after the run ended"


@pytest.mark.usefixtures("server_packages", "no_run_in_progress")
def test_a_running_server_is_used_and_left_running(server: ServerToStart, tmp_path: Path) -> None:
    """A ``running_server`` module is reached at its url; TANGO neither starts nor stops it."""
    already_running = ModulesInUse(ModulesFile({STAND_IN: server}), tmp_path)
    started = already_running.start(STAND_IN, server)
    try:
        with using_modules(
            ModulesFile({STAND_IN: RunningServer(run=RunMode.RUNNING_SERVER, url=server.url)}),
        ):
            loop = run_stand_in()
        assert loop.loop_model.remote_url() == server.url
        assert started.process.poll() is None, "TANGO stopped a server it did not start"
    finally:
        already_running.close()

    assert started.process.poll() is not None, "close left a server that start had started running"


@pytest.mark.usefixtures("no_run_in_progress")
def test_without_a_modules_file_an_external_module_is_refused() -> None:
    """A config with an external module needs a modules file, and says so; nothing is guessed."""
    with using_modules(None), pytest.raises(ConfigError, match="--modules"):
        Workflow(stand_in_config())


@pytest.mark.usefixtures("no_run_in_progress")
def test_a_module_the_modules_file_does_not_name_is_refused() -> None:
    """A module the modules file does not name is a ConfigError listing those it names."""
    with (
        using_modules(ModulesFile({})),
        pytest.raises(ConfigError, match="does not say how module 'stand_in' runs"),
    ):
        Workflow(stand_in_config())


@pytest.mark.usefixtures("server_packages", "no_run_in_progress")
def test_a_server_that_stops_before_answering_is_refused_with_its_log(tmp_path: Path) -> None:
    """A server that exits (here: its template folder is missing) is a ConfigError quoting the end of its log."""
    modules = ModulesFile({STAND_IN: stand_in_server(free_port(), tmp_path / "missing")})
    with (
        using_modules(modules),
        pytest.raises(ConfigError, match=r"(?s)stopped with exit code 3.*not found"),
    ):
        Workflow(stand_in_config())


@pytest.mark.usefixtures("no_run_in_progress")
def test_a_port_in_use_is_refused(server: ServerToStart) -> None:
    """A port something else listens on is a ConfigError naming it; TANGO starts nothing there."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((LOCALHOST, server.port))
        listener.listen()
        with (
            using_modules(ModulesFile({STAND_IN: server})),
            pytest.raises(ConfigError, match=f"Port {server.port}"),
        ):
            Workflow(stand_in_config())


@pytest.mark.parametrize("command", ["run", "validate"])
def test_run_and_validate_take_a_modules_file(command: str) -> None:
    """``--modules FILE`` parses to a Path; without it there is none."""
    save = ["--no-save"] if command == "run" else []
    given = _build_parser().parse_args([command, "f.yml", *save, "--modules", "m.yml"])
    assert given.modules == Path("m.yml")
    assert _build_parser().parse_args([command, "f.yml", *save]).modules is None


def test_a_server_whose_start_is_interrupted_is_stopped(
    server: ServerToStart,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ctrl-C while TANGO waits for a server it started stops that server; none outlives the run."""
    processes: list[subprocess.Popen[bytes]] = []

    def start_sleeper(arguments: list[str], log: IO[bytes], module_name: str) -> subprocess.Popen[bytes]:
        del arguments
        process = real_start_process([sys.executable, "-c", "import time; time.sleep(60)"], log, module_name)
        processes.append(process)
        return process

    def interrupted(started: object, module_name: str) -> None:
        del started, module_name
        raise KeyboardInterrupt

    real_start_process = module_servers.start_process
    monkeypatch.setattr(module_servers, "start_process", start_sleeper)
    monkeypatch.setattr(module_servers, "wait_until_answering", interrupted)
    modules = ModulesInUse(ModulesFile({STAND_IN: server}), tmp_path)

    with pytest.raises(KeyboardInterrupt):
        modules.server_url(STAND_IN, server)

    (process,) = processes
    assert process.poll() is not None


def test_a_malformed_answer_while_a_server_starts_counts_as_no_answer_yet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A server still binding may answer with a broken status line; TANGO keeps waiting rather than failing."""

    def broken(url: str, timeout: float) -> object:
        del url, timeout
        raise http.client.BadStatusLine("")

    monkeypatch.setattr(module_servers.urllib.request, "urlopen", broken)

    assert module_servers.answers("http://127.0.0.1:1") is False
