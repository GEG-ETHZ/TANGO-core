# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The demo's comparison of two result sets."""

from __future__ import annotations

import math
from pathlib import Path

import yaml
from compare_results import differences, result_differences

STEM = "run"


def write_results(directory: Path, temperature: float, solve_seconds: float) -> Path:
    """Write the three result files of one run into ``directory``."""
    directory.mkdir()
    results = {"grouped_subsurface": {"T_outlet": [temperature], "solve_seconds": [solve_seconds]}}
    (directory / f"{STEM}.results.yml").write_text(yaml.safe_dump(results), encoding="utf-8")
    (directory / f"{STEM}.smry.csv").write_text(
        f"T_outlet [K],raft_solve_seconds [s]\n{temperature!r},{solve_seconds!r}\n",
        encoding="utf-8",
    )
    (directory / f"{STEM}.econ.csv").write_text("LCOE [USD/kWh]\n0.1\n", encoding="utf-8")
    return directory


def test_two_runs_that_differ_only_in_wall_time_have_no_differences(tmp_path: Path) -> None:
    """Wall-time fields and columns are skipped; everything else matches."""
    first = write_results(tmp_path / "a", temperature=436.79, solve_seconds=80.0)
    second = write_results(tmp_path / "b", temperature=436.79, solve_seconds=95.0)

    assert result_differences(first, second, STEM) == []


def test_a_difference_in_the_last_digit_is_reported_in_every_file(tmp_path: Path) -> None:
    """The comparison is exact: one ulp apart is a difference, in results.yml and smry.csv alike."""
    first = write_results(tmp_path / "a", temperature=436.79, solve_seconds=80.0)
    second = write_results(tmp_path / "b", temperature=math.nextafter(436.79, math.inf), solve_seconds=80.0)

    found = result_differences(first, second, STEM)

    assert len(found) == 2
    assert found[0].startswith(f"{STEM}.results.yml.grouped_subsurface.T_outlet[0]")
    assert found[1].startswith(f"{STEM}.smry.csv[0].T_outlet [K]")


def test_nan_matches_nan_and_missing_keys_are_reported() -> None:
    """NaN in both runs is no difference; a key in only one run is."""
    assert differences({"x": float("nan")}, {"x": float("nan")}, "r") == []
    assert differences({"x": 1.0}, {"x": 1.0, "y": 2.0}, "r") == ["r: keys in only one: ['y']"]


def test_skipped_keys_are_left_out_wherever_they_appear() -> None:
    """A key named to be skipped, such as a connection setting two runs differ in, is no difference."""
    first = {"components": {"loop": {"module_config": "t.yaml", "url": None, "module": "raft"}}}
    second = {
        "components": {"loop": {"module_config": None, "url": "http://127.0.0.1:8765", "module": "raft"}},
    }

    assert differences(first, second, "r", skipped_keys=frozenset({"module_config", "url"})) == []
    assert len(differences(first, second, "r")) == 2
