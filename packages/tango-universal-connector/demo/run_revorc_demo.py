# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Evaluate a representative year with RevORC in its own environment, in its process and over HTTP, and compare.

RevORC runs in its own uv project, the RevORC module, with the versions it was tested with, so
TANGO's environment cannot import it. That module is not in this repository: the demo expects a
local copy in ``modules/revorc`` (a folder git ignores). The demo evaluates the same points both ways: in RevORC's
environment, ``modules/revorc/demo/evaluate_in_process.py`` evaluates them with the module the
server serves; from TANGO's environment, ``HttpSurfacePlantBackend`` sends them to the RevORC
server. The results must be exactly equal. The summary also gives each evaluation's time and the
server's share of a round trip.

The 288 points are 12 months of 24 hours: the ORC (``power``) at one brine state inside RevORC's
declared ranges, with an ambient temperature that follows the seasons and the day around RevORC's
reference mean of 9.7 °C. They illustrate a step's batch; they are not a site's data.

Usage, after ``uv sync --locked`` in ``modules/revorc``, from this project:
``uv run python demo/run_revorc_demo.py [--repeats 5] [--port 8766]``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from compare_results import differences
from processes import run_timed, serving

import tango_core
from tango_module_sdk.contract.routes import EVALUATE
from tango_module_sdk.contract.surface_plant import (
    OperatingPoint,
    OperatingPoints,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
)
from tango_universal_connector.plant_client import HttpSurfacePlantBackend, connect_surface_plant

DESCRIPTION = "Evaluate a representative year with RevORC in its process and over HTTP, and compare."
"""The command's description."""
TANGO_ROOT = Path(tango_core.__file__).resolve().parents[2]
"""The TANGO-core checkout, which holds the RevORC server's project."""
REVORC_PROJECT = TANGO_ROOT / "modules" / "revorc"
"""The RevORC server's uv project, with RevORC's own environment."""
REVORC_BIN = REVORC_PROJECT / ".venv" / ("Scripts" if os.name == "nt" else "bin")
"""Where RevORC's environment keeps its commands: ``python`` and ``tango-revorc-serve``."""
REVORC_TEMPLATE_DIR = REVORC_PROJECT / "templates"
"""RevORC's template folder, which both ways read the template from."""
SETUP = PlantSetup(template="revorc_module.yaml", fluid="H2O")
"""The template and the brine, the same for both ways."""
"""The route the backend times each evaluation under."""

MONTHS = 12
HOURS_PER_DAY = 24
ZERO_CELSIUS_K = 273.15
"""0 °C in K."""
PASCAL_PER_BAR = 1.0e5
"""1 bar in Pa."""
MEAN_AMBIENT_C = 9.7
"""The year's mean ambient temperature (°C), RevORC's one-stage reference."""
SEASONAL_AMPLITUDE_K = 9.0
"""How far the monthly mean ambient temperature swings from the year's mean (K)."""
DAILY_AMPLITUDE_K = 4.0
"""How far the hourly ambient temperature swings from the month's mean (K)."""
WARMEST_MONTH = 7
"""July."""
WARMEST_HOUR = 15
"""15:00."""
BRINE_INLET_C = 105.0
BRINE_PRESSURE_BAR = 18.0
BRINE_MASS_RATE_KG_S = 6.0
BRINE_MIN_OUTLET_C = 70.0
LISTED_DIFFERENCES = 20
"""How many differences the summary lists."""
MILLISECONDS_PER_SECOND = 1000.0


def ambient_c(month: int, hour: int) -> float:
    """Return the ambient temperature (°C) of ``hour`` (0-23) on a day of ``month`` (1-12)."""
    seasonal = SEASONAL_AMPLITUDE_K * math.cos(2 * math.pi * (month - WARMEST_MONTH) / MONTHS)
    daily = DAILY_AMPLITUDE_K * math.cos(2 * math.pi * (hour - WARMEST_HOUR) / HOURS_PER_DAY)
    return MEAN_AMBIENT_C + seasonal + daily


def representative_year() -> OperatingPoints:
    """Return the 288 hours of the representative year, month by month, hour by hour, in SI units."""
    return OperatingPoints(
        points=[
            OperatingPoint(
                mode=PlantMode.POWER,
                brine_inlet_temperature=BRINE_INLET_C + ZERO_CELSIUS_K,
                brine_inlet_pressure=BRINE_PRESSURE_BAR * PASCAL_PER_BAR,
                brine_available_mass_rate=BRINE_MASS_RATE_KG_S,
                brine_min_outlet_temperature=BRINE_MIN_OUTLET_C + ZERO_CELSIUS_K,
                ambient_temperature=ambient_c(month, hour) + ZERO_CELSIUS_K,
            )
            for month in range(1, MONTHS + 1)
            for hour in range(HOURS_PER_DAY)
        ],
    )


@dataclass(frozen=True)
class Evaluations:
    """One way's evaluations of the same points: the settings, the first results and the times."""

    settings: PlantSettings
    """What the module reported when the session opened."""
    results: PlantResults
    """The first evaluation's results."""
    evaluate_seconds: list[float]
    """Each evaluation's wall time (s): in RevORC's process, or TANGO's whole call to the server."""
    repeats_identical: bool
    """Whether every later evaluation gave exactly the first one's results."""
    server_seconds: float | None = None
    """The server's own time (s), summed over the evaluations; ``None`` in process."""


def in_process(points_file: Path, out_dir: Path, repeats: int) -> Evaluations:
    """Evaluate the points in RevORC's environment, in its process, and read the run back."""
    run_file = out_dir / "in_process.json"
    command = [
        str(REVORC_BIN / "python"),
        str(REVORC_PROJECT / "demo" / "evaluate_in_process.py"),
        "--points",
        str(points_file),
        "--out",
        str(run_file),
        "--repeats",
        str(repeats),
        "--template-dir",
        str(REVORC_TEMPLATE_DIR),
        "--template",
        SETUP.template,
    ]
    run_timed(command, out_dir / "in_process.log", REVORC_PROJECT)
    run = json.loads(run_file.read_text(encoding="utf-8"))
    return Evaluations(
        settings=PlantSettings.model_validate(run["settings"]),
        results=PlantResults.model_validate(run["results"]),
        evaluate_seconds=[float(seconds) for seconds in run["evaluate_seconds"]],
        repeats_identical=bool(run["repeats_identical"]),
    )


def over_http(points: OperatingPoints, out_dir: Path, port: int, repeats: int) -> Evaluations:
    """Serve RevORC from its environment and evaluate the points from TANGO's, through the backend."""
    command = [
        str(REVORC_BIN / "tango-revorc-serve"),
        "--template-dir",
        str(REVORC_TEMPLATE_DIR),
        "--port",
        str(port),
    ]
    with serving(command, port, out_dir / "revorc_server.log", "RevORC") as url:
        backend = connect_surface_plant(url)
        try:
            settings = backend.describe(SETUP)
            timed = [timed_evaluation(backend, points) for _ in range(repeats)]
            route = backend.timings[EVALUATE.label]
        finally:
            backend.close()
    first = timed[0][0]
    return Evaluations(
        settings=settings,
        results=first,
        evaluate_seconds=[seconds for _, seconds in timed],
        repeats_identical=all(results == first for results, _ in timed),
        server_seconds=route.server_seconds,
    )


def timed_evaluation(backend: HttpSurfacePlantBackend, points: OperatingPoints) -> tuple[PlantResults, float]:
    """Return the backend's results for ``points`` and the wall time (s) of the call, JSON both ways included."""
    begun = time.perf_counter()
    results = backend.evaluate(points)
    return results, time.perf_counter() - begun


def found_differences(direct: Evaluations, served: Evaluations) -> list[str]:
    """Return every place where the two ways' settings or results differ, exactly."""
    return differences(
        direct.settings.model_dump(),
        served.settings.model_dump(),
        "settings",
    ) + differences(direct.results.model_dump(), served.results.model_dump(), "results")


def timing_rows(direct: Evaluations, served: Evaluations, point_count: int) -> list[tuple[str, str, str]]:
    """Return the summary's timing table: one row per measure, in RevORC's process and over HTTP."""
    served_server = (served.server_seconds or 0.0) / len(served.evaluate_seconds)
    served_mean = statistics.fmean(served.evaluate_seconds)
    between = served_mean - served_server
    return [
        ("First evaluation (s)", f"{direct.evaluate_seconds[0]:.3f}", f"{served.evaluate_seconds[0]:.3f}"),
        (
            "Mean evaluation, all repeats (s)",
            f"{statistics.fmean(direct.evaluate_seconds):.3f}",
            f"{served_mean:.3f}",
        ),
        ("Server's own time per evaluation (s)", "", f"{served_server:.3f}"),
        ("Between the processes per evaluation (s)", "", f"{between:.3f} ({between / served_mean:.1%})"),
        (
            "Between the processes per point (ms)",
            "",
            f"{between / point_count * MILLISECONDS_PER_SECOND:.3f}",
        ),
    ]


def summary(direct: Evaluations, served: Evaluations, point_count: int, found: list[str]) -> str:
    """Return the comparison and the timings, in Markdown."""
    verdict = (
        f"The {point_count} results over HTTP equal those in RevORC's process exactly."
        if not found
        else f"{len(found)} differences between the results over HTTP and in RevORC's process:"
    )
    listed = [f"- {line}" for line in found[:LISTED_DIFFERENCES]]
    repeats = (
        f"Repeated evaluations gave identical results: in process {direct.repeats_identical}, "
        f"over HTTP {served.repeats_identical}."
    )
    rows = timing_rows(direct, served, point_count)
    table = [
        "| Measure | In RevORC's process | Over HTTP from TANGO's process |",
        "| --- | ---: | ---: |",
        *(f"| {name} | {direct_value} | {served_value} |" for name, direct_value, served_value in rows),
    ]
    return "\n".join([verdict, *listed, "", repeats, "", *table])


def write_timings(path: Path, direct: Evaluations, served: Evaluations) -> None:
    """Write both ways' times as JSON."""
    timings: dict[str, Any] = {
        "in_process": {"evaluate_seconds": direct.evaluate_seconds},
        "over_http": {"evaluate_seconds": served.evaluate_seconds, "server_seconds": served.server_seconds},
    }
    path.write_text(json.dumps(timings, indent=1) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the demo; print the comparison and return 1 if the results differ."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument(
        "--repeats",
        type=int,
        default=5,
        help="Evaluations of the year each way (default 5).",
    )
    parser.add_argument("--port", type=int, default=8766, help="The RevORC server's port (default 8766).")
    parser.add_argument("--out", type=Path, default=Path("demo/out/revorc"), help="Where the run goes.")
    arguments = parser.parse_args(argv)
    if arguments.repeats < 1:
        parser.error("--repeats must be at least 1.")
    if not (REVORC_BIN / "tango-revorc-serve").is_file():
        parser.error(f"RevORC's environment is not installed; run `uv sync --locked` in {REVORC_PROJECT}.")
    out_dir = arguments.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    points = representative_year()
    points_file = out_dir / "points.json"
    points_file.write_text(points.model_dump_json(indent=1), encoding="utf-8")
    direct = in_process(points_file, out_dir, arguments.repeats)
    served = over_http(points, out_dir, arguments.port, arguments.repeats)
    found = found_differences(direct, served)
    report = summary(direct, served, len(points.points), found)
    (out_dir / "summary.md").write_text(report + "\n", encoding="utf-8")
    write_timings(out_dir / "timings.json", direct, served)
    print(report)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
