# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The CSV writers as they were before a run returned a result object: they read the live workflow.

Kept only as the reference that ``test_results_export.py`` compares the
current writers with, byte for byte. Do not change this file to make a
test pass; a difference means the written files changed.
"""

from __future__ import annotations

import csv
import dataclasses
from pathlib import Path
from typing import Any

from tango_core.components.well.grouped_subsurface import (
    SEGMENT_NAMES,
    NumericalGroupedSubsurface,
    RaftGroupedSubsurface,
)
from tango_core.core.units import FIELD_UNITS
from tango_core.workflows.workflow import Workflow

_TIME_DECIMALS: int = 6


def _with_unit(column: str, field_name: str) -> str:
    return f"{column} [{FIELD_UNITS[field_name]}]"


def write_legacy_results(wf: Workflow, save_dir: Path, stem: str) -> list[Path]:
    """Write the three files the way ``write_results(wf, ...)`` did."""
    save_dir.mkdir(parents=True, exist_ok=True)
    written = [save_dir / f"{stem}.results.yml", save_dir / f"{stem}.smry.csv"]
    wf.to_file(written[0])
    _write_timestep_summary_csv(wf, written[1])
    if wf._economic is not None:
        written.append(save_dir / f"{stem}.econ.csv")
        _write_economic_summary_csv(wf, written[2])
    return written


def _named_histories(wf: Workflow) -> list[tuple[str, Any, list[float]]]:
    """``(name, history, step end times)`` for every component, plus a ``grouped_subsurface``'s segments or RAFT.

    A segment or RAFT is named ``"<name>.<part>"`` and shares its
    component's step end times, since it records whenever the component does.
    """
    named: list[tuple[str, Any, list[float]]] = []
    for name, component in wf._orchestrator.components.items():
        t_end = component.time_history.t_end
        named.append((name, getattr(component, "history", None), t_end))
        if isinstance(component, NumericalGroupedSubsurface):
            named += [
                (f"{name}.{segment_name}", segment.history, t_end)
                for segment_name, segment in zip(SEGMENT_NAMES, component.segments(), strict=True)
            ]
        elif isinstance(component, RaftGroupedSubsurface):
            named.append((f"{name}.raft", component.raft.history, t_end))
    return named


def _write_timestep_summary_csv(wf: Workflow, path: Path) -> None:
    """One row per recorded step end time (s); columns are every component's own scalar history fields.

    Components on different grids, or with different ``save_interval``s,
    record at different times; each value sits in the row of its own
    step's end time, and a component with no step ending at a row's time
    leaves that cell empty.
    """
    columns: dict[str, dict[float, Any]] = {}
    for name, history, t_end in _named_histories(wf):
        if history is None:
            continue
        for f in dataclasses.fields(history):
            values = getattr(history, f.name)
            if not isinstance(values, list) or not values or isinstance(values[0], (list, tuple)):
                # Not a plain per-timestep list at all (e.g. GraphSurfaceHistory's
                # node_history, a dict[node][quantity] -> list[value] snapshot --
                # see that class's own docstring for why), empty, or
                # spatially-resolved (e.g. NumericalWellHistory.T_cells, one list
                # per timestep), or a whole series per timestep (e.g.
                # GringartenReservoirHistory.injection_step_starts) -- none of
                # these fit a flat per-timestep table.
                continue
            columns[_with_unit(f"{name}_{f.name}", f.name)] = {
                round(time, _TIME_DECIMALS): value for time, value in zip(t_end, values, strict=True)
            }

    times = sorted({time for by_time in columns.values() for time in by_time})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["time [s]", *columns.keys()])
        for time in times:
            writer.writerow([time, *(by_time.get(time, "") for by_time in columns.values())])


def _write_economic_summary_csv(wf: Workflow, path: Path) -> None:
    """One row: every field of the economic component's final state.

    Caller (``write_results``) already checked ``wf._economic is not
    None`` -- this assert is for mypy's benefit only, documenting that
    invariant rather than adding a new runtime check.
    """
    assert wf._economic is not None
    state = wf._economic.state
    fields = [f.name for f in dataclasses.fields(state)]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([_with_unit(name, name) for name in fields])
        writer.writerow([getattr(state, name).get_fresh() for name in fields])
