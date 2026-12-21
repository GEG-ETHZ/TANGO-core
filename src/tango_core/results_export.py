# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Write a run's result to disk as three files.

``result = wf.run()`` gives the result, and ``write_results(result, DIR,
stem)`` writes it. ``tango_core run --save-dir DIR`` does both. The files:

- ``<stem>.results.yml``: the full results, ``to_config_dict(result)`` --
  every component's complete config AND final solved state/history,
  reloadable with ``Workflow.from_file()`` for further analysis. This is the
  authoritative, complete record. The ``.results`` part keeps it from
  having the same name as the input file it came from.
- ``<stem>.smry.csv``: ``summary_table(result)``. One row per step end
  time, one column per ``<component>_<field>`` for every SCALAR (not
  spatially-resolved) series across all components -- a flat,
  spreadsheet-friendly view of how the run evolved. Deliberately excludes
  spatially-resolved fields (e.g. a numerical well's ``T_cells``, one
  profile per timestep) and the values inside the surface plant, since
  those don't fit a flat per-timestep table; the full ``.yml`` output above
  is where that detail lives.
- ``<stem>.econ.csv``: ``economic_summary(result)``. One row, every value
  of the economic model (CAPEX/LCOE/net power/...) -- omitted entirely if
  the config has no ``economic:`` block, since there's nothing to write.

Every CSV column header ends in its unit, e.g. ``production_well_T_outlet
[K]`` (``[-]`` for a dimensionless quantity), from the unit each
series and each economic value of the result carries.

An external simulator's own output files go next to these, in
``<stem>.raft/`` for a RAFT subsurface; ``keep_external_outputs`` sets that
up before the run, and the result names the folders in ``external_outputs``.
"""

from __future__ import annotations

import csv
from pathlib import Path

import yaml

from tango_core.components.well.grouped_subsurface import RaftGroupedSubsurface
from tango_core.results import RunResult, economic_summary, summary_table, to_config_dict
from tango_core.workflows.workflow import Workflow


def keep_external_outputs(wf: Workflow, save_dir: Path, stem: str) -> list[Path]:
    """Have each RAFT subsurface keep its own output files (VTKs, flow logs) in ``save_dir``.

    Call before ``wf.run()``. With one RAFT component the directory is
    ``<stem>.raft/``; with several, ``<stem>.<component>.raft/``.

    Returns:
        The directories RAFT will write into.
    """
    rafts = [
        (name, component)
        for name, component in wf._orchestrator.components.items()
        if isinstance(component, RaftGroupedSubsurface)
    ]
    directories = []
    for name, component in rafts:
        directory = save_dir / (f"{stem}.raft" if len(rafts) == 1 else f"{stem}.{name}.raft")
        component.raft.set_output_dir(directory)
        directories.append(directory)
    return directories


def write_results(result: RunResult, save_dir: Path, stem: str) -> list[Path]:
    """Write ``<stem>.results.yml``/``.smry.csv``/``.econ.csv`` into ``save_dir``.

    Args:
        result: What ``Workflow.run()`` returned.
        save_dir: Directory to write into; created if it doesn't exist.
        stem: Base filename (no extension) -- typically the input YAML's
            own stem.

    Returns:
        Paths actually written, in the order listed in this module's own
        docstring.

    Raises:
        TypeError: ``result`` is not a ``RunResult``, e.g. the ``Workflow``
            itself, which this function took before.
    """
    require_result(result, "write_results")
    save_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    yaml_path = save_dir / f"{stem}.results.yml"
    yaml_path.write_text(yaml.safe_dump(to_config_dict(result), sort_keys=False), encoding="utf-8")
    written.append(yaml_path)

    smry_path = save_dir / f"{stem}.smry.csv"
    _write_timestep_summary_csv(result, smry_path)
    written.append(smry_path)

    if result.economics is not None:
        econ_path = save_dir / f"{stem}.econ.csv"
        _write_economic_summary_csv(result, econ_path)
        written.append(econ_path)

    return written


def require_result(result: object, function: str) -> None:
    """Fail with a helpful message when ``function`` was given something other than a run's result.

    Raises:
        TypeError: ``result`` is not a ``RunResult``.
    """
    if not isinstance(result, RunResult):
        raise TypeError(
            f"{function}() takes the result of a run, not a {type(result).__name__}: "
            f"pass what Workflow.run() returned, e.g. `result = wf.run()` and then `{function}(result, ...)`.",
        )


def _write_timestep_summary_csv(result: RunResult, path: Path) -> None:
    """One row per recorded step end time (s); columns are every component's own scalar series.

    Components on different grids, or with different ``save_interval``s,
    record at different times; each value sits in the row of its own
    step's end time, and a component with no step ending at a row's time
    leaves that cell empty (see ``summary_table``).
    """
    table = summary_table(result)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["time [s]", *(f"{column.name} [{column.unit}]" for column in table.columns)])
        for row, time in enumerate(table.time):
            writer.writerow(
                [time, *("" if (value := column.values[row]) is None else value for column in table.columns)],
            )


def _write_economic_summary_csv(result: RunResult, path: Path) -> None:
    """One row: every economic value, with the shut-in time and the operating fraction."""
    summary = economic_summary(result)
    assert summary is not None  # the caller checked result.economics
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([f"{name} [{quantity.unit}]" for name, quantity in summary.items()])
        writer.writerow([quantity.value for quantity in summary.values()])
