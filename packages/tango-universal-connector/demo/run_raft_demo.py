"""Run TANGO's RAFT example with RAFT in TANGO's process and behind the connector's server, and compare.

Both runs use ``tango_core run --save-dir`` on TANGO's own example
(``templates/AGS_ORC_electric_raft.yml``), shortened to ``--years`` steps. The second
config differs from the first in one line, ``raft.server_url``. The runs go one after the
other, so neither slows the other down; with real RAFT each takes about a minute and a half
per simulated year. Every process the demo starts is stopped when it ends, however it ends.

Usage, from this project: ``uv run python demo/run_raft_demo.py [--years 3] [--port 8765]``
"""

from __future__ import annotations

import argparse
import csv
import socket
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import tango_core
import yaml
from compare_results import result_differences

DESCRIPTION = "Run TANGO's RAFT example with RAFT in process and over HTTP, and compare the results."
"""The command's description."""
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
LOCALHOST = "127.0.0.1"
"""Where the RAFT server listens."""
SERVER_START_SECONDS = 60.0
"""How long the RAFT server may take to start listening."""
STOP_SECONDS = 10.0
"""How long a started process may take to stop before it is killed."""
POLL_SECONDS = 0.5
"""How often to check whether the server listens."""
LISTED_DIFFERENCES = 20
"""How many differences the summary lists."""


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


def prepared_run(out_dir: Path, name: str, years: int, server_url: str | None) -> Run:
    """Write the config of one run into ``out_dir/name`` and return the run."""
    run_dir = out_dir / name
    return Run(name, write_config(run_dir, years, server_url), run_dir / "results")


def stop(process: subprocess.Popen[bytes]) -> None:
    """Stop ``process`` if it still runs: terminate it, and kill it after ``STOP_SECONDS``."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=STOP_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@contextmanager
def started(
    command: Sequence[str], log_path: Path, cwd: Path | None = None
) -> Iterator[subprocess.Popen[bytes]]:
    """Start ``command``, its output in ``log_path``; stop it when the context closes, however it closes."""
    with log_path.open("wb") as log:
        process = subprocess.Popen(list(command), cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
    try:
        yield process
    finally:
        stop(process)


def run_timed(command: Sequence[str], log_path: Path, cwd: Path) -> float:
    """Run ``command`` from ``cwd`` to its end, with its output in ``log_path``; return its wall time (s).

    Raises:
        RuntimeError: The command failed.
    """
    begun = time.monotonic()
    with started(command, log_path, cwd) as process:
        exit_code = process.wait()
    if exit_code != 0:
        raise RuntimeError(f"{Path(command[0]).name} failed with code {exit_code}; see {log_path}.")
    return time.monotonic() - begun


def port_in_use(port: int) -> bool:
    """Return whether something already listens on ``port`` of the local machine."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((LOCALHOST, port)) == 0


def wait_until_listening(server: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
    """Wait until ``server`` answers at ``url``, and check that it is still the one answering.

    Raises:
        RuntimeError: The server stopped, or did not listen within ``SERVER_START_SECONDS``.
    """
    deadline = time.monotonic() + SERVER_START_SECONDS
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"The RAFT server stopped with code {server.returncode}; see {log_path}.")
        try:
            httpx.get(f"{url}/v1/info", timeout=POLL_SECONDS)
        except httpx.TransportError:
            time.sleep(POLL_SECONDS)
            continue
        if server.poll() is not None:
            raise RuntimeError(f"The RAFT server stopped with code {server.returncode}; see {log_path}.")
        return
    raise RuntimeError(f"The RAFT server did not listen within {SERVER_START_SECONDS} s; see {log_path}.")


@contextmanager
def serving_raft(port: int, log_path: Path) -> Iterator[str]:
    """Serve RAFT on ``port`` while the context is open, with its output in ``log_path``; yield its URL.

    Raises:
        RuntimeError: Something already listens on ``port``, such as a server left from an earlier
            run; the over-HTTP run would otherwise talk to it instead of the server started here.
    """
    if port_in_use(port):
        raise RuntimeError(f"Port {port} is already in use; stop what listens there, or pass another --port.")
    command = [
        str(VENV_BIN / "tango-connector-serve-raft"),
        "--template",
        str(RAFT_TEMPLATE),
        "--port",
        str(port),
    ]
    url = f"http://{LOCALHOST}:{port}"
    with started(command, log_path) as server:
        wait_until_listening(server, url, log_path)
        yield url


def tango_run_command(run: Run) -> list[str]:
    """Return the command that runs ``run`` with TANGO and saves its results."""
    return [str(VENV_BIN / "tango_core"), "run", str(run.config), "--save-dir", str(run.save_dir)]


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
    return "\n".join(lines + [f"- {line}" for line in found[:LISTED_DIFFERENCES]])


def main(argv: Sequence[str] | None = None) -> int:
    """Run the demo; print the comparison and return 1 if the results differ."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--years", type=int, default=3, help="Simulated years (default 3).")
    parser.add_argument("--port", type=int, default=8765, help="The RAFT server's port (default 8765).")
    parser.add_argument(
        "--out", type=Path, default=Path("demo/out"), help="Where runs and logs go (default demo/out)."
    )
    arguments = parser.parse_args(argv)
    out_dir = arguments.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    with serving_raft(arguments.port, out_dir / "raft_server.log") as server_url:
        runs = [
            prepared_run(out_dir, "in_process", arguments.years, None),
            prepared_run(out_dir, "over_http", arguments.years, server_url),
        ]
        wall_times = {
            run.name: run_timed(tango_run_command(run), out_dir / f"{run.name}.log", TANGO_ROOT)
            for run in runs
        }
    found = result_differences(runs[0].save_dir, runs[1].save_dir, STEM, CONFIG_DIFFERENCE)
    report = summary(runs, wall_times, found)
    (out_dir / "summary.md").write_text(report + "\n", encoding="utf-8")
    print(report)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
