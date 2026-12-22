# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Each module's log level, set apart from TANGO's own: asked on the command line, held per call in process.

Over REST the level travels with the session TANGO opens; the connector's tests cover that leg.
"""

from __future__ import annotations

import argparse
import logging
from importlib.metadata import EntryPoint, EntryPoints
from pathlib import Path

import pytest
from stand_in_modules import FixedPlant

from tango_core.cli import _build_parser, _cmd_run, module_log_level_argument
from tango_core.core.errors import ConfigError
from tango_core.external import module_log_levels
from tango_core.external.in_process import DEFAULT_MODULE_LOG_LEVEL, InProcessSurfacePlantBackend
from tango_core.external.module_log_levels import request_module_log_levels, requested_module_log_level
from tango_module_sdk.contract.envelope import LogLevel
from tango_module_sdk.contract.surface_plant import (
    OperatingPoint,
    OperatingPoints,
    PlantMode,
    PlantResults,
    PlantSetup,
)
from tango_module_sdk.module_logging import module_logger
from tango_module_sdk.modules import MODULE_ENTRY_POINT_GROUP

PLANT_SETUP = PlantSetup(template="plant.yaml", fluid="H2O")
"""What TANGO tells the plant when it opens."""


class LevelRecordingPlant(FixedPlant):
    """The fixed plant, noting the level its package logs at during each call."""

    def __init__(self, template_dir: Path) -> None:
        """Start with no levels noted."""
        super().__init__(template_dir)
        self.levels: list[int] = []

    def evaluate(self, inputs: OperatingPoints) -> PlantResults:
        """Note the effective level of this module's logger, then answer as the fixed plant."""
        self.levels.append(module_logger(self).getEffectiveLevel())
        return super().evaluate(inputs)


@pytest.fixture(autouse=True)
def no_requested_levels(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test with no level asked, and restore the request afterwards."""
    monkeypatch.setattr(module_log_levels, "requested_levels", {})


@pytest.fixture
def installed_my_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``my_loop`` the only installed module."""
    installed = EntryPoints(
        [EntryPoint(name="my_loop", value="somewhere:MY_LOOP", group=MODULE_ENTRY_POINT_GROUP)],
    )
    monkeypatch.setattr(module_log_levels, "entry_points", lambda *, group: installed)


def evaluate_once(backend: InProcessSurfacePlantBackend, plant: LevelRecordingPlant) -> int:
    """Run one evaluation of ``plant`` through ``backend``; return the level its package logged at."""
    backend.describe(PLANT_SETUP)
    backend.evaluate(OperatingPoints(points=[OperatingPoint(mode=PlantMode.OFF)]))
    return plant.levels[-1]


@pytest.mark.parametrize(
    ("text", "expected"),
    [("my_loop=DEBUG", ("my_loop", LogLevel.DEBUG)), ("my_plant=info", ("my_plant", LogLevel.INFO))],
)
def test_a_module_log_level_is_a_name_and_a_level(text: str, expected: tuple[str, LogLevel]) -> None:
    """``MODULE=LEVEL`` parses to the name and the level, whatever the level's case."""
    assert module_log_level_argument(text) == expected


@pytest.mark.parametrize("text", ["my_loop", "=DEBUG", "my_loop=LOUD", "my_loop="])
def test_a_module_log_level_without_a_name_or_known_level_is_refused(text: str) -> None:
    """A value missing its name, its ``=`` or a known level is an argument error listing the levels."""
    with pytest.raises(argparse.ArgumentTypeError, match="MODULE=LEVEL.*DEBUG"):
        module_log_level_argument(text)


@pytest.mark.usefixtures("installed_my_loop")
def test_a_requested_level_is_kept_for_its_module() -> None:
    """The level asked for an installed module is what the wrapper reaching it reads; others have none."""
    request_module_log_levels({"my_loop": LogLevel.DEBUG})

    assert requested_module_log_level("my_loop") is LogLevel.DEBUG
    assert requested_module_log_level("my_plant") is None


@pytest.mark.usefixtures("installed_my_loop")
def test_a_level_for_a_module_not_installed_is_refused() -> None:
    """A misspelt module name is a ConfigError listing the installed modules, and nothing is kept."""
    with pytest.raises(ConfigError, match=r"'my_loops'.*\['my_loop'\]"):
        request_module_log_levels({"my_loops": LogLevel.DEBUG})

    assert requested_module_log_level("my_loops") is None


@pytest.mark.usefixtures("installed_my_loop")
def test_a_level_for_a_module_only_on_a_server_is_kept() -> None:
    """A module the modules file runs on a server need not be installed in TANGO's environment."""
    request_module_log_levels({"elsewhere": LogLevel.DEBUG}, in_modules_file={"elsewhere"})

    assert requested_module_log_level("elsewhere") is LogLevel.DEBUG


@pytest.mark.usefixtures("installed_my_loop")
def test_a_refused_name_lists_the_installed_modules_and_those_in_the_modules_file() -> None:
    """The ConfigError names every module a level could have been asked for."""
    with pytest.raises(ConfigError, match=r"'my_loops'.*\['elsewhere', 'my_loop'\]"):
        request_module_log_levels({"my_loops": LogLevel.DEBUG}, in_modules_file={"elsewhere"})


@pytest.mark.usefixtures("installed_my_loop")
def test_the_run_command_accepts_a_level_for_a_module_its_modules_file_runs_on_a_server(
    tmp_path: Path,
) -> None:
    """``tango_core run`` reads the modules file before it checks the names ``--module-log-level`` gives."""
    modules_file = tmp_path / "modules.yml"
    modules_file.write_text(
        "elsewhere:\n  run: running_server\n  url: http://127.0.0.1:8765\n",
        encoding="utf-8",
    )
    args = _build_parser().parse_args(
        [
            "run",
            str(tmp_path / "no_such_scenario.yml"),
            "--no-save",
            "--modules",
            str(modules_file),
            "--module-log-level",
            "elsewhere=DEBUG",
        ],
    )

    _cmd_run(args, "INFO")

    assert requested_module_log_level("elsewhere") is LogLevel.DEBUG


def test_in_process_a_module_logs_at_the_default_whatever_tangos_level(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """TANGO logging at DEBUG leaves a module it was not asked about at the adapter's default."""
    caplog.set_level(logging.DEBUG)
    plant = LevelRecordingPlant(tmp_path)
    backend = InProcessSurfacePlantBackend("recording plant", plant)

    assert evaluate_once(backend, plant) == logging.getLevelNamesMapping()[DEFAULT_MODULE_LOG_LEVEL.value]


def test_in_process_a_modules_level_holds_for_each_call_and_no_longer(tmp_path: Path) -> None:
    """The level given holds during the module's call; afterwards its logger is as it was."""
    plant = LevelRecordingPlant(tmp_path)
    backend = InProcessSurfacePlantBackend("recording plant", plant, log_level=LogLevel.DEBUG)
    logger = module_logger(plant)
    before = logger.level

    assert evaluate_once(backend, plant) == logging.DEBUG
    assert logger.level == before
