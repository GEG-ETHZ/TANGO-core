# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for ``results_export.write_results``.

Uses a reduced timestep count (fast) rather than any template's own
full length -- this is about the file-writing mechanism, not physics, so
there's no reason to pay for a full-length run.
"""

from __future__ import annotations

import csv
import dataclasses
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from external_model_examples import example_config
from profiled_loop import PROFILED_LOOP_NAME, TRIAL_STEPS_STATISTIC, ProfiledLoop

from tango_core import results_export
from tango_core.workflows.workflow import Workflow

_TEMPLATES_DIR = Path(__file__).parents[2] / "templates"
_N_TSTEPS_FAST = 3


def _run_fast(filename: str) -> Workflow:
    """Run the template ``filename`` for ``_N_TSTEPS_FAST`` timesteps."""
    cfg = Workflow.from_file(_TEMPLATES_DIR / filename).to_dict()
    return _run_config_fast(cfg)


def _names_a_module(filename: str) -> bool:
    """Return whether the template ``filename`` has a component run by a module."""
    cfg: dict[str, Any] = yaml.safe_load((_TEMPLATES_DIR / filename).read_text(encoding="utf-8"))
    return any("module" in component for component in cfg["components"].values())


def _run_config_fast(cfg: dict[str, Any]) -> Workflow:
    """Run ``cfg`` for ``_N_TSTEPS_FAST`` timesteps."""
    cfg["sim_config"]["num_tsteps"] = _N_TSTEPS_FAST
    wf = Workflow(cfg)
    wf.run()
    return wf


def _csv_headers(paths: list[Path]) -> dict[str, list[str]]:
    """Return the header of each CSV file among ``paths``, by file name."""
    headers = {}
    for path in paths:
        if path.suffix == ".csv":
            with path.open(encoding="utf-8") as f:
                headers[path.name] = next(csv.reader(f))
    return headers


def test_write_results_writes_three_files(tmp_path: Path) -> None:
    """write_results() writes exactly the .results.yml/.smry.csv/.econ.csv paths it returns."""
    wf = _run_fast("hydro_sf_electric.yml")
    written = results_export.write_results(wf, tmp_path, "hydro_sf_electric")

    assert written == [
        tmp_path / "hydro_sf_electric.results.yml",
        tmp_path / "hydro_sf_electric.smry.csv",
        tmp_path / "hydro_sf_electric.econ.csv",
    ]
    for path in written:
        assert path.exists()


def test_full_yaml_is_reloadable(tmp_path: Path) -> None:
    """The .results.yml file round-trips through Workflow.from_file with state intact."""
    wf = _run_fast("hydro_sf_electric.yml")
    results_export.write_results(wf, tmp_path, "hydro_sf_electric")

    reloaded = Workflow.from_file(tmp_path / "hydro_sf_electric.results.yml")
    assert reloaded.title == wf.title
    assert reloaded._economic is not None
    assert wf._economic is not None
    assert reloaded._economic.state.LCOE.get_fresh() == wf._economic.state.LCOE.get_fresh()


def test_smry_csv_has_one_row_per_timestep(tmp_path: Path) -> None:
    """.smry.csv has one row per step end time and skips spatially-resolved fields."""
    wf = _run_fast("hydro_sf_electric.yml")
    results_export.write_results(wf, tmp_path, "hydro_sf_electric")

    with (tmp_path / "hydro_sf_electric.smry.csv").open(encoding="utf-8") as f:
        rows = list(csv.reader(f))

    header, data_rows = rows[0], rows[1:]
    assert len(data_rows) == _N_TSTEPS_FAST
    assert header[0] == "time [s]"
    # Every component's own scalar history fields should show up as columns,
    # with units, e.g. the injection well's inlet/outlet temperature.
    assert "injection_well_T_inlet [K]" in header
    assert "injection_well_T_outlet [K]" in header
    # Spatially-resolved fields (one list per timestep) must NOT show up --
    # they don't fit a flat per-timestep table (see this module's own
    # docstring / _write_timestep_summary_csv's comment for why).
    assert not any(column.startswith("injection_well_T_cells") for column in header)


def test_econ_csv_matches_economic_state(tmp_path: Path) -> None:
    """.econ.csv's single row matches every field of the economic component's state."""
    wf = _run_fast("hydro_sf_electric.yml")
    results_export.write_results(wf, tmp_path, "hydro_sf_electric")

    with (tmp_path / "hydro_sf_electric.econ.csv").open(encoding="utf-8") as f:
        header, row = list(csv.reader(f))

    assert wf._economic is not None
    state = wf._economic.state
    names = [column.split(" [")[0] for column in header]
    for name, value in zip(names, row, strict=True):
        assert float(value) == getattr(state, name).get_fresh()
    assert {f.name for f in dataclasses.fields(state)} == set(names)
    assert "LCOE [USD/kWh]" in header


def test_econ_csv_omitted_without_economic_block(tmp_path: Path) -> None:
    """No economic: block -> no .econ.csv, but the other two files still land."""
    cfg = Workflow.from_file(_TEMPLATES_DIR / "hydro_sf_electric.yml").to_dict()
    cfg["sim_config"]["num_tsteps"] = _N_TSTEPS_FAST
    del cfg["economic"]
    wf = Workflow(cfg)
    wf.run()

    written = results_export.write_results(wf, tmp_path, "no_economic")

    assert written == [
        tmp_path / "no_economic.results.yml",
        tmp_path / "no_economic.smry.csv",
    ]
    assert not (tmp_path / "no_economic.econ.csv").exists()


@pytest.mark.parametrize("filename", sorted(p.name for p in _TEMPLATES_DIR.glob("*.yml")))
def test_every_csv_column_has_a_unit(filename: str, tmp_path: Path) -> None:
    """Every template's CSV headers all end in ``[unit]``; a field missing from FIELD_UNITS raises.

    A template whose loop is a module needs that module installed; the loop module's columns are
    checked on the tests' own example (``test_every_csv_column_of_a_loop_module_has_a_unit``).
    """
    if _names_a_module(filename):
        pytest.skip(f"{filename} runs a loop module, which these tests do not install")
    wf = _run_fast(filename)
    for name, header in _csv_headers(results_export.write_results(wf, tmp_path, "out")).items():
        assert all(re.fullmatch(r".+ \[[^\]]+\]", column) for column in header), name


def test_every_csv_column_of_a_loop_module_has_a_unit(
    tmp_path: Path,
    profiled_loop: type[ProfiledLoop],
) -> None:
    """A run with a loop module, its statistics included, writes a unit in every CSV header too."""
    del profiled_loop
    wf = _run_config_fast(example_config())
    for name, header in _csv_headers(results_export.write_results(wf, tmp_path, "out")).items():
        assert all(re.fullmatch(r".+ \[[^\]]+\]", column) for column in header), name


def test_smry_csv_has_a_column_per_loop_model_statistic(
    tmp_path: Path,
    profiled_loop: type[ProfiledLoop],
) -> None:
    """A loop model's own statistics get one column each, named and unitized as the model reported them."""
    del profiled_loop
    wf = _run_config_fast(example_config())
    results_export.write_results(wf, tmp_path, "loop")

    with (tmp_path / "loop.smry.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    column = f"grouped_subsurface.{PROFILED_LOOP_NAME}_{TRIAL_STEPS_STATISTIC} [-]"
    assert [float(row[column]) for row in rows] == pytest.approx([1.0] * _N_TSTEPS_FAST)


def test_the_outputs_reference_names_a_loop_models_columns_after_its_module() -> None:
    """The generated reference writes a loop model's columns as the export does: ``<name>.<module>_<value>``."""
    reference = (
        _TEMPLATES_DIR.parent / "docs" / "reference" / "generated" / "outputs-grouped_subsurface.md"
    ).read_text(
        encoding="utf-8",
    )

    assert "`<name>.<module>_P_inlet`" in reference
    assert "`<name>.<module>_<statistic>`" in reference
    assert "loop_model_" not in reference
