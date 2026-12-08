# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Evaluate a batch of operating points with RevORC in this process, for the connector's RevORC demo.

The demo (``packages/tango-universal-connector/demo/run_revorc_demo.py``) runs this in RevORC's
environment with the same points it sends over HTTP. It evaluates them ``--repeats`` times with
the module the server serves, and writes the settings, the results and each evaluation's time.

Usage, from ``servers/revorc``:
``uv run python demo/evaluate_in_process.py --points points.json --out in_process.json``
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from tango_revorc_server.plant import RevOrcPlant
from tango_revorc_server.serve import DEFAULT_CONFIG_DIR
from tango_universal_connector.contract.surface_plant import (
    OperatingPoints,
    PlantResults,
    PlantSettings,
    PlantSetup,
)

DEFAULT_CONFIG = "revorc_module.yaml"
"""The module config the demo opens its session with."""
DEFAULT_FLUID = "H2O"
"""TANGO's name for the brine in its examples."""


class InProcessRun(BaseModel):
    """What one in-process evaluation run gives: the settings, the results, and each evaluation's time."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    settings: PlantSettings
    """What ``describe`` reported."""
    results: PlantResults
    """The results of the first evaluation."""
    evaluate_seconds: list[float] = Field(min_length=1)
    """The wall time (s) of each evaluation, the first one included."""
    repeats_identical: bool
    """Whether every repeated evaluation gave exactly the first one's results."""


def evaluate_in_process(
    config_dir: Path,
    setup: PlantSetup,
    points: OperatingPoints,
    repeats: int,
) -> InProcessRun:
    """Describe the module with ``setup``, then evaluate ``points`` ``repeats`` times and time each one."""
    plant = RevOrcPlant(config_dir)
    settings = plant.describe(setup)
    timed = [timed_evaluation(plant, points) for _ in range(repeats)]
    first = timed[0][0]
    return InProcessRun(
        settings=settings,
        results=first,
        evaluate_seconds=[seconds for _, seconds in timed],
        repeats_identical=all(results == first for results, _ in timed),
    )


def timed_evaluation(plant: RevOrcPlant, points: OperatingPoints) -> tuple[PlantResults, float]:
    """Return ``plant``'s results for ``points`` and the wall time (s) the evaluation took."""
    begun = time.perf_counter()
    results = plant.evaluate(points)
    return results, time.perf_counter() - begun


def main(argv: Sequence[str] | None = None) -> int:
    """Evaluate the points file and write the run."""
    parser = argparse.ArgumentParser(description="Evaluate operating points with RevORC in this process.")
    parser.add_argument("--points", type=Path, required=True, help="The operating points, as JSON.")
    parser.add_argument("--out", type=Path, required=True, help="Where the run goes, as JSON.")
    parser.add_argument("--repeats", type=int, default=5, help="Evaluations of the same points (default 5).")
    parser.add_argument("--config-dir", type=Path, default=DEFAULT_CONFIG_DIR, help="The module configs.")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG,
        help=f"The module config (default {DEFAULT_CONFIG}).",
    )
    arguments = parser.parse_args(argv)
    if arguments.repeats < 1:
        parser.error("--repeats must be at least 1.")
    points = OperatingPoints.model_validate_json(arguments.points.read_text(encoding="utf-8"))
    setup = PlantSetup(config=arguments.config, fluid=DEFAULT_FLUID)
    run = evaluate_in_process(arguments.config_dir.resolve(), setup, points, arguments.repeats)
    arguments.out.write_text(run.model_dump_json(indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
