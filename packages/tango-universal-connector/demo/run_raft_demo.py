# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Run TANGO's RAFT example with RAFT in TANGO's process and behind the connector's server, and compare.

Both runs use ``tango_core run --save-dir`` on TANGO's own example
(``templates/AGS_ORC_electric_raft.yml``), shortened to ``--years`` steps, with the same config.
Only their modules files differ: the first runs RAFT in TANGO's process, the second on the RAFT
module's server (``run: running_server`` and its ``url``). The runs go one after the other, so
neither slows the other down; with real RAFT each takes about a minute and a half per simulated
year. Every process the demo starts is stopped when it ends, however it ends.

The summary also says where each run's time went (``time_breakdown``): in TANGO's process,
between the processes, and on RAFT's side; ``timings.json`` holds the same numbers.

Usage, from this project: ``uv run python demo/run_raft_demo.py [--years 3] [--port 8765]``
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml
from compare_results import result_differences
from processes import run_timed, serving
from time_breakdown import TimeBreakdown, breakdown_in_process, breakdown_over_http, markdown

import tango_core
from tango_core.external.modules_file import InProcessModule, ModulesFile, RunMode, RunningServer
from tango_universal_connector.timing import TIMINGS_FILE_ENV

DESCRIPTION = "Run TANGO's RAFT example with RAFT in process and over HTTP, and compare the results."
"""The command's description."""
TANGO_ROOT = Path(tango_core.__file__).resolve().parents[2]
"""The TANGO-core checkout; its example's template paths are relative to it."""
EXAMPLE_CONFIG = TANGO_ROOT / "templates" / "AGS_ORC_electric_raft.yml"
"""TANGO's RAFT example."""
RAFT_MODULE_NAME = "raft"
"""The name the RAFT module registers, which the example's scenario and the modules files use."""
RAFT_TEMPLATE = TANGO_ROOT / "modules" / "raft" / "templates" / "config_example_AGS_coupled_single.yaml"
"""The RAFT template that example uses; the server is started on its folder."""
VENV_BIN = Path(sys.executable).parent
"""Where this environment's commands are: ``tango_core`` and the RAFT module's ``tango-raft-serve``."""
CONFIG_DIFFERENCE: frozenset[str] = frozenset()
"""The config settings the two runs differ in: none, since only their modules files differ."""
STEM = "raft_example"
"""The name of each run's config, and so of its result files."""
LISTED_DIFFERENCES = 20
"""How many differences the summary lists."""
SOLVE_SECONDS_COLUMN = "grouped_subsurface.raft_solve_seconds [s]"
"""TANGO's wall time of each step's RAFT trials, in the run's summary CSV."""
HTTP_TIMINGS = "http_timings.jsonl"
"""The file, in the over-HTTP run's folder, its backend writes its call timings to."""


@dataclass(frozen=True)
class Run:
    """One TANGO run: its name, its config and where its results go."""

    name: str
    config: Path
    modules: Path
    save_dir: Path


def write_config(run_dir: Path, years: int) -> Path:
    """Write TANGO's RAFT example for ``years`` steps into ``run_dir``; both runs get the same one."""
    config: dict[str, Any] = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    config["sim_config"]["num_tsteps"] = years
    path = run_dir / f"{STEM}.yml"
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return path


def write_modules(run_dir: Path, server_url: str | None) -> Path:
    """Write the modules file of one run into ``run_dir``: RAFT in TANGO's process, or on ``server_url``."""
    raft = (
        InProcessModule(run=RunMode.IN_PROCESS, template_dir=RAFT_TEMPLATE.parent)
        if server_url is None
        else RunningServer(run=RunMode.RUNNING_SERVER, url=server_url)
    )
    path = run_dir / "modules.yml"
    path.write_text(ModulesFile({RAFT_MODULE_NAME: raft}).model_dump_json(indent=1), encoding="utf-8")
    return path


def prepared_run(out_dir: Path, name: str, years: int, server_url: str | None) -> Run:
    """Write the config and the modules file of one run into ``out_dir/name`` and return the run."""
    run_dir = out_dir / name
    run_dir.mkdir(parents=True, exist_ok=True)
    return Run(name, write_config(run_dir, years), write_modules(run_dir, server_url), run_dir / "results")


@contextmanager
def serving_raft(port: int, log_path: Path) -> Generator[str, None, None]:
    """Serve RAFT on ``port`` while the context is open, with its output in ``log_path``; yield its URL.

    Raises:
        RuntimeError: Something already listens on ``port``, such as a server left from an earlier
            run; the over-HTTP run would otherwise talk to it instead of the server started here.
    """
    command = [
        str(VENV_BIN / "tango-raft-serve"),
        "--template-dir",
        str(RAFT_TEMPLATE.parent),
        "--port",
        str(port),
    ]
    with serving(command, port, log_path, "RAFT") as url:
        yield url


def tango_run_command(run: Run) -> list[str]:
    """Return the command that runs ``run`` with TANGO and saves its results."""
    return [
        str(VENV_BIN / "tango_core"),
        "run",
        str(run.config),
        "--modules",
        str(run.modules),
        "--save-dir",
        str(run.save_dir),
    ]


def column(save_dir: Path, suffix: str, name: str) -> list[str]:
    """Return one column of a run's ``<stem>.<suffix>`` CSV file."""
    with (save_dir / f"{STEM}.{suffix}").open(encoding="utf-8", newline="") as handle:
        return [row[name] for row in csv.DictReader(handle)]


def summary(runs: Sequence[Run], wall_times: dict[str, float], found: list[str]) -> str:
    """Return the comparison as Markdown: outlet temperature per year, trials, LCOE and wall time."""
    lines = [
        (
            "| Run | Production temperature per year (K) | RAFT trials per year "
            "| LCOE (USD/kWh) | Wall time (s) |"
        ),
        "|---|---|---|---|---|",
    ]
    for run in runs:
        temperatures = ", ".join(
            f"{float(t):.3f}" for t in column(run.save_dir, "smry.csv", "grouped_subsurface_T_outlet [K]")
        )
        trials = ", ".join(
            f"{float(n):.0f}"
            for n in column(run.save_dir, "smry.csv", "grouped_subsurface.raft_trial_solves [-]")
        )
        (lcoe,) = column(run.save_dir, "econ.csv", "LCOE [USD/kWh]")
        lines.append(
            f"| {run.name} | {temperatures} | {trials} | {float(lcoe):.6f} | {wall_times[run.name]:.0f} |",
        )
    lines.append("")
    lines.append(
        f"{len(found)} differences in results.yml, smry.csv and econ.csv "
        "(wall-time fields left out; the two runs differ only in their modules files).",
    )
    return "\n".join(lines + [f"- {line}" for line in found[:LISTED_DIFFERENCES]])


def write_timings(path: Path, breakdowns: Mapping[str, TimeBreakdown], timings_file: Path) -> None:
    """Write the runs' time breakdowns, and the over-HTTP run's call timings by route, as JSON."""
    routes = [json.loads(line)["routes"] for line in timings_file.read_text(encoding="utf-8").splitlines()]
    content = {"breakdowns": {name: asdict(split) for name, split in breakdowns.items()}, "routes": routes}
    path.write_text(json.dumps(content, indent=1) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the demo; print the comparison and return 1 if the results differ."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--years", type=int, default=3, help="Simulated years (default 3).")
    parser.add_argument("--port", type=int, default=8765, help="The RAFT server's port (default 8765).")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("demo/out"),
        help="Where runs and logs go (default demo/out).",
    )
    arguments = parser.parse_args(argv)
    out_dir = arguments.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    with serving_raft(arguments.port, out_dir / "raft_server.log") as server_url:
        runs = [
            prepared_run(out_dir, "in_process", arguments.years, None),
            prepared_run(out_dir, "over_http", arguments.years, server_url),
        ]
        timings_file = out_dir / "over_http" / HTTP_TIMINGS
        timings_file.unlink(missing_ok=True)
        environments = {"in_process": None, "over_http": {TIMINGS_FILE_ENV: str(timings_file)}}
        wall_times = {
            run.name: run_timed(
                tango_run_command(run),
                out_dir / f"{run.name}.log",
                TANGO_ROOT,
                environments[run.name],
            )
            for run in runs
        }
    breakdowns = {
        "in_process": breakdown_in_process(
            wall_times["in_process"],
            [float(value) for value in column(runs[0].save_dir, "smry.csv", SOLVE_SECONDS_COLUMN)],
        ),
        "over_http": breakdown_over_http(
            wall_times["over_http"],
            timings_file.read_text(encoding="utf-8").splitlines(),
        ),
    }
    found = result_differences(runs[0].save_dir, runs[1].save_dir, STEM, CONFIG_DIFFERENCE)
    report = summary(runs, wall_times, found) + "\n\nWhere the time went:\n\n" + markdown(breakdowns)
    (out_dir / "summary.md").write_text(report + "\n", encoding="utf-8")
    write_timings(out_dir / "timings.json", breakdowns, timings_file)
    print(report)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
