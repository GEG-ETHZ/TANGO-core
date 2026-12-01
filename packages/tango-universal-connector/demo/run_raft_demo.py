"""Run TANGO's RAFT example with RAFT in TANGO's process and behind the connector's server, and compare.

Both runs use ``tango_core run --save-dir`` on TANGO's own example
(``templates/AGS_ORC_electric_raft.yml``), shortened to ``--years`` steps. The second
config differs from the first in one line, ``raft.server_url``. The runs go in parallel;
with real RAFT each takes about two minutes per simulated year.

Usage, from this project: ``uv run python demo/run_raft_demo.py [--years 3] [--port 8765]``
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import tango_core
import yaml
from compare_results import result_differences

TANGO_ROOT = Path(tango_core.__file__).resolve().parents[2]
"""The TANGO-core checkout; its example's template paths are relative to it."""
EXAMPLE_CONFIG = TANGO_ROOT / "templates" / "AGS_ORC_electric_raft.yml"
"""TANGO's RAFT example."""
RAFT_TEMPLATE = TANGO_ROOT / "templates" / "raft" / "config_example_AGS_coupled_single.yaml"
"""The RAFT template that example uses; the server reads its own copy of it."""
VENV_BIN = Path(sys.executable).parent
"""Where this environment's commands are: ``tango_core`` and ``tango-connector-serve-raft``."""
CONFIG_DIFFERENCE = frozenset({"server_url"})
"""The one config setting the two runs differ in; results.yml echoes it, so the comparison leaves it out."""
STEM = "raft_example"
"""The name of each run's config, and so of its result files."""
SERVER_START_SECONDS = 60.0
"""How long the RAFT server may take to start listening."""
POLL_SECONDS = 0.5
"""How often to check whether it listens."""


@dataclass(frozen=True)
class Run:
    """One TANGO run: its name, its config and where its results go."""

    name: str
    config: Path
    save_dir: Path


def write_config(run_dir: Path, years: int, server_url: str | None) -> Path:
    """Write TANGO's RAFT example for ``years`` steps into ``run_dir``, on ``server_url`` if given."""
    config: dict[str, Any] = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    config["sim_config"]["num_tsteps"] = years
    if server_url is not None:
        config["components"]["grouped_subsurface"]["raft"]["server_url"] = server_url
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / f"{STEM}.yml"
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return path


def start_server(port: int, log_path: Path) -> subprocess.Popen[bytes]:
    """Start the RAFT server on ``port``, logging to ``log_path``, and wait until it listens.

    Raises:
        RuntimeError: The server stopped, or did not listen within ``SERVER_START_SECONDS``.
    """
    command = [
        str(VENV_BIN / "tango-connector-serve-raft"),
        "--template",
        str(RAFT_TEMPLATE),
        "--port",
        str(port),
    ]
    with log_path.open("wb") as log:
        server = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + SERVER_START_SECONDS
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"The RAFT server stopped with code {server.returncode}; see {log_path}.")
        try:
            httpx.get(f"http://127.0.0.1:{port}/v1/info", timeout=POLL_SECONDS)
        except httpx.TransportError:
            time.sleep(POLL_SECONDS)
            continue
        return server
    server.terminate()
    raise RuntimeError(f"The RAFT server did not listen within {SERVER_START_SECONDS} s; see {log_path}.")


def run_in_parallel(runs: Sequence[Run], out_dir: Path) -> dict[str, float]:
    """Run every TANGO run at once from TANGO's checkout; return each one's wall time (s).

    Raises:
        RuntimeError: A run failed.
    """
    started = time.monotonic()
    processes: dict[str, subprocess.Popen[bytes]] = {}
    for run in runs:
        command = [str(VENV_BIN / "tango_core"), "run", str(run.config), "--save-dir", str(run.save_dir)]
        with (out_dir / f"{run.name}.log").open("wb") as log:
            processes[run.name] = subprocess.Popen(
                command, cwd=TANGO_ROOT, stdout=log, stderr=subprocess.STDOUT
            )
    wall_times: dict[str, float] = {}
    while len(wall_times) < len(processes):
        for name, process in processes.items():
            if name in wall_times or process.poll() is None:
                continue
            if process.returncode != 0:
                raise RuntimeError(
                    f"The {name} run failed with code {process.returncode}; see {out_dir / name}.log."
                )
            wall_times[name] = time.monotonic() - started
        time.sleep(POLL_SECONDS)
    return wall_times


def column(save_dir: Path, suffix: str, name: str) -> list[str]:
    """Return one column of a run's ``<stem>.<suffix>`` CSV file."""
    with (save_dir / f"{STEM}.{suffix}").open(encoding="utf-8", newline="") as handle:
        return [row[name] for row in csv.DictReader(handle)]


def summary(runs: Sequence[Run], wall_times: dict[str, float], found: list[str]) -> str:
    """Return the comparison as Markdown: outlet temperature per year, trials, LCOE and wall time."""
    lines = [
        "| Run | Production temperature per year (K) | RAFT trials per year "
        "| LCOE (USD/kWh) | Wall time (s) |",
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
            f"| {run.name} | {temperatures} | {trials} | {float(lcoe):.6f} | {wall_times[run.name]:.0f} |"
        )
    lines.append("")
    lines.append(
        f"{len(found)} differences in results.yml, smry.csv and econ.csv "
        "(wall-time fields and the raft.server_url setting left out)."
    )
    return "\n".join(lines + [f"- {line}" for line in found[:20]])


def main(argv: Sequence[str] | None = None) -> int:
    """Run the demo; print the comparison and return 1 if the results differ."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--years", type=int, default=3, help="Simulated years (default 3).")
    parser.add_argument("--port", type=int, default=8765, help="The RAFT server's port (default 8765).")
    parser.add_argument(
        "--out", type=Path, default=Path("demo/out"), help="Where runs and logs go (default demo/out)."
    )
    arguments = parser.parse_args(argv)
    out_dir = arguments.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    server_url = f"http://127.0.0.1:{arguments.port}"
    runs = [
        Run(
            "in_process",
            write_config(out_dir / "in_process", arguments.years, None),
            out_dir / "in_process" / "results",
        ),
        Run(
            "over_http",
            write_config(out_dir / "over_http", arguments.years, server_url),
            out_dir / "over_http" / "results",
        ),
    ]
    server = start_server(arguments.port, out_dir / "raft_server.log")
    try:
        wall_times = run_in_parallel(runs, out_dir)
    finally:
        server.terminate()
        server.wait()
    found = result_differences(runs[0].save_dir, runs[1].save_dir, STEM, CONFIG_DIFFERENCE)
    report = summary(runs, wall_times, found)
    (out_dir / "summary.md").write_text(report + "\n", encoding="utf-8")
    print(report)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
