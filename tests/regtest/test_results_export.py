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

import pytest
import yaml
from legacy_results_export import write_legacy_results

from tango_core import results_export
from tango_core.results import RunResult
from tango_core.workflows.workflow import Workflow

_TEMPLATES_DIR = Path(__file__).parents[2] / "templates"
_N_TSTEPS_FAST = 4


def _run_fast(
    filename: str,
    request: pytest.FixtureRequest | None = None,
    save_interval: int | None = 1,
) -> tuple[Workflow, RunResult]:
    """Run ``filename`` for ``_N_TSTEPS_FAST`` timesteps; a RAFT subsurface runs against the fake RAFT.

    Returns the workflow, for the checks against its live state, and the run's result.
    """
    cfg = Workflow.from_file(_TEMPLATES_DIR / filename).to_dict()
    cfg["sim_config"]["num_tsteps"] = _N_TSTEPS_FAST
    for component in cfg["components"].values():
        component["save_interval"] = save_interval
        if component.get("variant") == "raft":
            assert request is not None, f"{filename} needs the fake_raft fixture"
            request.getfixturevalue("fake_raft")
            component["raft"]["template"] = str(request.getfixturevalue("raft_template"))
    wf = Workflow(cfg)
    return wf, wf.run()


def test_write_results_writes_three_files(tmp_path: Path) -> None:
    """write_results() writes exactly the .results.yml/.smry.csv/.econ.csv paths it returns."""
    _, result = _run_fast("hydro_sf_electric.yml")
    written = results_export.write_results(result, tmp_path, "hydro_sf_electric")

    assert written == [
        tmp_path / "hydro_sf_electric.results.yml",
        tmp_path / "hydro_sf_electric.smry.csv",
        tmp_path / "hydro_sf_electric.econ.csv",
    ]
    for path in written:
        assert path.exists()


def test_full_yaml_is_reloadable(tmp_path: Path) -> None:
    """The .results.yml file round-trips through Workflow.from_file with state intact."""
    wf, result = _run_fast("hydro_sf_electric.yml")
    results_export.write_results(result, tmp_path, "hydro_sf_electric")

    reloaded = Workflow.from_file(tmp_path / "hydro_sf_electric.results.yml")
    assert reloaded.title == wf.title
    assert reloaded._economic is not None
    assert wf._economic is not None
    assert reloaded._economic.state.LCOE.get_fresh() == wf._economic.state.LCOE.get_fresh()


def test_smry_csv_has_one_row_per_timestep(tmp_path: Path) -> None:
    """.smry.csv has one row per step end time and skips spatially-resolved fields."""
    wf, result = _run_fast("hydro_sf_electric.yml")
    results_export.write_results(result, tmp_path, "hydro_sf_electric")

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
    wf, result = _run_fast("hydro_sf_electric.yml")
    results_export.write_results(result, tmp_path, "hydro_sf_electric")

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
    result = Workflow(cfg).run()

    written = results_export.write_results(result, tmp_path, "no_economic")

    assert written == [
        tmp_path / "no_economic.results.yml",
        tmp_path / "no_economic.smry.csv",
    ]
    assert not (tmp_path / "no_economic.econ.csv").exists()


@pytest.mark.parametrize("filename", sorted(p.name for p in _TEMPLATES_DIR.glob("*.yml")))
def test_every_csv_column_has_a_unit(filename: str, tmp_path: Path, request: pytest.FixtureRequest) -> None:
    """Every template's CSV headers all end in ``[unit]``; a field missing from FIELD_UNITS raises."""
    _, result = _run_fast(filename, request)
    for path in results_export.write_results(result, tmp_path, "out"):
        if path.suffix != ".csv":
            continue
        with path.open(encoding="utf-8") as f:
            header = next(csv.reader(f))
        assert all(re.fullmatch(r".+ \[[^\]]+\]", column) for column in header), path.name


@pytest.mark.parametrize("save_interval", [1, 2, None])
@pytest.mark.parametrize("filename", sorted(p.name for p in _TEMPLATES_DIR.glob("*.yml")))
def test_files_are_what_was_written_before_a_run_returned_a_result(
    filename: str,
    save_interval: int | None,
    tmp_path: Path,
    request: pytest.FixtureRequest,
) -> None:
    """Every file written from the result equals the one the old writers made from the workflow.

    The CSV files are equal byte for byte; the results file has the same content.

    ``save_interval`` 2 skips the last of the four steps and ``None`` records
    nothing, so the final state has to come from the result's ``unrecorded_final`` block.
    """
    wf, result = _run_fast(filename, request, save_interval)
    new = results_export.write_results(result, tmp_path / "new", "out")
    old = write_legacy_results(wf, tmp_path / "old", "out")

    assert [path.name for path in new] == [path.name for path in old]
    for new_path, old_path in zip(new, old, strict=True):
        if new_path.suffix == ".yml":
            # Same content; the order of keys within a block is the new writer's own.
            assert _canonical(new_path) == _canonical(old_path), new_path.name
        else:
            assert new_path.read_bytes() == old_path.read_bytes(), new_path.name


def _canonical(path: Path) -> str:
    """A results file's content with its keys sorted, so two files with the same content compare equal."""
    return yaml.safe_dump(yaml.safe_load(path.read_text(encoding="utf-8")), sort_keys=True)


def test_files_are_written_without_the_workflow(tmp_path: Path) -> None:
    """The result alone is enough: the workflow is gone before the files are written."""
    wf, result = _run_fast("hydro_sf_electric.yml")
    del wf

    written = results_export.write_results(result, tmp_path, "out")

    assert [path.name for path in written] == ["out.results.yml", "out.smry.csv", "out.econ.csv"]


def test_a_workflow_is_refused_with_the_new_call(tmp_path: Path) -> None:
    """Passing the workflow, as before this function took a result, says what to pass instead."""
    wf, _ = _run_fast("hydro_sf_electric.yml")

    with pytest.raises(TypeError, match=r"pass what Workflow\.run\(\) returned"):
        results_export.write_results(wf, tmp_path, "out")  # type: ignore[arg-type]
