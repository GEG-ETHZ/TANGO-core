# Proposal

## Why

A run has no result that a program can hold. `Workflow.run()` returns nothing, and afterwards the result is whatever state the finished workflow is left in. A caller either reaches into private attributes (`wf._orchestrator.components[...]`, `wf._economic`) or reads the files the command line writes. A program that takes the second way calls `write_results` into a temporary folder and parses the two CSV files back, splitting `name [unit]` headers to recover the units. The CSV columns are then its only contract with TANGO-core, and they have already changed once between releases.

A program that uses TANGO-core as a library, for example a service that runs simulations on request, needs the result in memory, to pass it on and to store it. Going through files is a detour it should not need.

## What Changes

- `Workflow.run()` returns a result object. It returned `None` before, so existing callers keep working.
- The result object is a snapshot of the complete record of a run, treated as read-only: the resolved config, every component's recorded series and time axis, the sizing totals, the economics, the shut-in, the units of every field, the folders an external simulator wrote to, and the TANGO-core version.
- The result object stores each fact once. What can be computed from it is a function, not a stored value: a step's end time, a component's final state and outlet, the operating fraction, the flat table of scalar series, and the economic summary.
- Nested results get one shape. The segments of a grouped subsurface, RAFT's own values and the equipment inside the surface plant are named parts of their component, laid out like a component.
- Units move out of the CSV writer. One table in TANGO-core defines the unit of every result field, and in a result every series and every economic value carries its unit.
- **BREAKING**: `write_results` takes the result object, not a `Workflow`. The call becomes `result = wf.run()` followed by `write_results(result, save_dir, stem)`.
- **BREAKING**: `write_phase_diagrams` takes the result object, not a `Workflow`.
- The files written are unchanged: `<stem>.results.yml`, `<stem>.smry.csv`, `<stem>.econ.csv` and the phase diagrams have the same content as today, for every template. `tango_core run --save-dir` behaves as before.
- The scripts in `applications/` and the tests read results from the result object, and no longer from private attributes of the workflow.

The work lands as two pull requests, so that each can be reviewed on its own:

1. The result object, `run()` returning it, and the three data files and the phase diagrams written from it.
2. Directly after it, the scripts in `applications/` and the tests moved to the result object.

Out of scope:

- Always recording the last accepted step in a component's series, whatever its `save_interval`. That is a separate task with its own spec. Until it lands, the result object stores a component's final state in the one case where the series do not hold it.
- Loading a written results file back into a result object. `<stem>.results.yml` stays loadable into a `Workflow`, as today.
- The files RAFT writes itself. The result object records only where they are.
- Changes in programs that use TANGO-core. They can switch to the result object after a release.

This change supersedes the planning note "flattened DataFrame of every time series" in `docs/tango_tasks.md`. The flat table of scalar series covers that need, and it lines components up by time where the note planned to raise on differing `save_interval` values.

## Capabilities

### New Capabilities

- `run-results`: what a run returns, what that result holds and guarantees, what is computed from it, and the files written from it.

### Modified Capabilities

None. `component-costs` names `.econ.csv` and the economic state, and neither changes its content or meaning.

## Impact

- **Code**: `workflows/workflow.py` (`run()` returns the result), a new module for the result object and its functions, `results_export.py` and `phase_diagrams.py` (take the result object), `cli.py` (passes it on), and the place that defines the units of result fields. In the second pull request: `applications/` and `tests/`.
- **Public API**: `write_results` and `write_phase_diagrams` change their first argument. Both are breaking for callers outside the repository; such a caller passes what `run()` returned in place of the workflow. The changelog records both.
- **Files on disk**: none change.
- **Dependencies**: none added.
- **Downstream**: after a release, a program that parses the CSV files to get a run's values can read the result object and drop the parsing.
- **Docs**: `docs/reference/cli.md`, `docs/runtime/one-run.md`, `docs/architecture/index.md` and `tests/README.md` describe result writing and need the new call; `docs/tango_tasks.md` loses the superseded note.
