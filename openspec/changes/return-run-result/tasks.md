# Tasks

Groups 1 to 7 are the first pull request. Group 8 is the second, opened directly after the first has merged.

## 1. Golden files and facts to pin first

- [x] 1.1 Keep a copy of the current writers as `tests/regtest/legacy_results_export.py` and add a test that runs every template in `templates/` at a reduced step count, at `save_interval` 1, 2 and `null`, and compares the files written from the result with theirs (templates that need RAFT run against the fake RAFT); verify the CSV files are equal byte for byte and the results file by content
- [x] 1.2 Make building a result fail when a block's `outlet` or `outlet_history` differs from its `mass_rate`, `P_outlet` and `h_outlet` values; verify every template builds, including the grouped subsurface, the RAFT variant and the `gringarten` reservoir
- [x] 1.3 Check the key order of every component block in today's `results.yml` against a regular order, and record the outcome in `design.md` D9 (it is irregular for the pumped production well and the grouped subsurface, so the results file keeps its content and not its key order)

## 2. Units

- [x] 2.1 Move `FIELD_UNITS` from `results_export.py` to `src/tango_core/core/units.py` with a function that returns a field's unit and raises a `KeyError` naming the field when there is none; verify `tests/regtest/test_results_export.py::test_every_csv_column_has_a_unit` still passes and `results_export.py` imports the table from the new module
- [x] 2.2 Add units for the quantities of the surface plant's equipment (`T`, `p`, `m`, `h`); verify with a unit test that every quantity `GraphSurface` records per node has a unit
- [x] 2.3 Add the units module to the core README's module list; verify `just lint` passes

## 3. The result object

- [x] 3.1 Create `src/tango_core/results.py` with the frozen classes of `design.md` D2 (`RunResult`, `ComponentResult`, `PartResult`, `TimeAxis`, `Series`), plain dicts for the lookups by name and tuple series; verify with unit tests that assigning to a field, and to an entry of a series, each raise
- [x] 3.3 Write `build_result(wf)`: the config section from the resolved config without any result block, one `ComponentResult` per component with its time axis, series and sizing, the economics without `shut_in_time` and `operating_fraction`, the shut-in, the TANGO-core version; verify on `hydro_sf_electric` that the config section contains no `state`, `history`, `outlet`, `outlet_history`, `time_history` or `sizing` key and that `Workflow(result.config)` builds
- [x] 3.4 Map nested results to parts in the builder: the surface plant's `node_history`, the three segments of a numerical grouped subsurface, and RAFT's history; verify with tests on `hydro_sf_electric`, `AGS_ORC_electric_grouped_subsurface` and `AGS_ORC_electric_raft` (fake RAFT) that each part's series have one entry per recorded step of its component
- [x] 3.10 Have the surface plant report the fluid of each recorded point (`GraphSurface.node_fluids`) and store it on the equipment parts; verify on `hydro_ORC_electric` that the parts name two fluids, the same ones the live plant reports, and that a well segment names none
- [x] 3.11 Make the result classes frozen pydantic models, like the config classes, with plain dicts for the lookups by name; verify that the JSON pydantic writes equals the plain form, that a result read back from its JSON is equal, that `RunResult.model_json_schema()` builds, and that the files and diagrams of every template are unchanged
- [x] 3.5 Store the final state, as `unrecorded_final`, only for a component whose last accepted step was not recorded; verify with `save_interval` 1 (none stored), 3 and `null` (it equals the component's state), each with and without a shut-in, and that `final()` answers in every case
- [x] 3.6 Store the unit of every field with its numbers (`Series.unit`, and a `Quantity` with value and unit per economic value), give every field a series even where nothing was recorded, and fail the build on a field without a unit; verify that every series and economic value has the unit the units table defines, that a component with `save_interval: null` has an empty series per field, and that a component recording an unknown field fails with an error naming it
- [x] 3.7 Fill `result.external_outputs` from the RAFT components that were given an output folder; verify with the fake RAFT that the folder set by `keep_external_outputs` appears under the component's name, and that a run without RAFT has none
- [x] 3.8 Make `Workflow.run()` return `build_result(self)`; verify that a second `run()` on the same workflow leaves the first result's values unchanged, and that the existing test suite passes with callers that ignore the return value
- [x] 3.9 Add a test in the style of `tests/unit/test_config_is_light.py` that imports the result classes and functions in a fresh process and fails when CoolProp, TESPy, numpy, scipy or `tango_core.components` was loaded; verify it passes, and fails when such an import is added to the result classes

## 4. Functions over the result

- [x] 4.1 Add `t_end`, `final`, `outlet`, `operating_fraction` and `mean`; verify each against the value the live workflow holds for `hydro_sf_electric` (which shuts in) and for a template that runs to the end
- [x] 4.2 Add `summary_table(result)` with today's rules: scalar series only, parts included under `<component>.<part>`, rows by step end time rounded to six decimals, no value where a series has no step ending at a row; verify with a config whose components record on different grids that the rows and gaps match what the current CSV writer produces
- [x] 4.3 Add `economic_summary(result)` returning value and unit by name for every economic value plus `shut_in_time` and `operating_fraction`, in today's column order, and nothing without economics; verify against the economic state of the live workflow with and without a shut-in
- [x] 4.4 Add `to_config_dict(result)` that rebuilds today's nested layout, regenerating `outlet`, `outlet_history`, `state`, `node_history`, the segment blocks and the economic state's two shut-in values; verify for every template that it has the content of `wf.to_dict()`; the order of keys within a block is its own (config first, then what the run produced)
- [x] 4.5 Document the result object and its functions in a new page under `docs/` with one worked example (run, read a series with its unit, take the summary table), and link it from `docs/reference/index.md`; verify the example runs as written and the docs build

## 5. Result files from the result

- [x] 5.1 Change `write_results` to `write_results(result, save_dir, stem)`, writing the three files from `to_config_dict`, `summary_table` and `economic_summary`, and raising a `TypeError` that says to pass what `run()` returned when it is given a `Workflow`; verify the golden test of 1.1 passes byte for byte for every template
- [x] 5.2 Update `tests/regtest/test_results_export.py` to run, take the result and write from it; verify every test there passes, including `test_full_yaml_is_reloadable`
- [x] 5.3 Add a test that discards the workflow after `run()` and still writes the three files from the kept result; verify it passes

## 6. Phase diagrams from the result

- [x] 6.1 Change `write_phase_diagrams` and the helpers it calls to read the plant graph and the fluid settings from `result.config`, the node states from the surface plant's parts, and the wells and reservoir from the other components' series and time axes, keeping `_covering_indices` for matching time grids; verify `grep -n "_orchestrator\|_economic" src/tango_core/phase_diagrams.py` finds nothing
- [x] 6.2 Raise a `TypeError` that says to pass what `run()` returned when `write_phase_diagrams` is given a `Workflow`; verify with a unit test
- [x] 6.3 Update `tests/regtest/test_phase_diagrams.py` to build figures from results; verify every test there passes, including the RAFT and grouped subsurface segment tests
- [x] 6.4 Compare the figure data (traces and frames, not the HTML's generated ids) of the diagram written from the result with the one the current code writes, for `hydro_sf_electric` and one ORC template; verify they are equal

## 7. Command line, docs and release notes

- [x] 7.1 Make `tango_core run` take the result from `wf.run()` and pass it to `write_results` and `write_phase_diagrams`; verify `tango_core run templates/hydro_sf_electric.yml --save-dir <dir>` writes the same four files and prints the same `Wrote:` lines as before, and that without `--save-dir` no file is written
- [x] 7.2 Update the module docstring of `results_export.py` and the pages `docs/reference/cli.md`, `docs/runtime/one-run.md`, `docs/architecture/index.md` and `tests/README.md` to the new call; verify `git grep -n "write_results(wf"` finds nothing and the docs build
- [x] 7.3 Remove the superseded note "flattened DataFrame of every time series" from `docs/tango_tasks.md`, pointing to the result object's summary table; verify no other note refers to it
- [x] 7.4 Add changelog entries under *In Development*: *Added* for the result object and its functions, *Breaking* for `write_results` and `write_phase_diagrams` taking the result, with the new call spelled out; verify the entries name both functions
- [x] 7.5 Measure what building the result adds to a run, as the time of `wf.run()` against the time of the solve alone, for five templates at full length, and record it in `design.md` (D1 and Risks) and in the pull request; verify it stays below 2% of the run time (measured: 0.4% to 0.6%)
- [x] 7.6 Run `just check` and the full template regression (`just test --templates`); verify both pass

## 8. Second pull request: scripts and tests read the result

- [ ] 8.1 Move every script in `applications/` that reads results through `wf._orchestrator` or `wf._economic` to the result object; verify `git grep -n "_orchestrator\|_economic" applications/` finds no line that reads a result, and that `tests/unit/test_opt_apps.py` passes
- [ ] 8.2 Run one demo and one optimisation script end to end before and after the move; verify their printed results and written files are the same
- [ ] 8.3 Move the tests that read results through private attributes of the workflow to the result object, leaving those that test the orchestrator or a component itself; verify the full test suite passes and list in the pull request which private accesses remain and why
- [ ] 8.4 Update the scripts' docstrings and `applications/README.md` where they describe reading `_orchestrator.components`; verify `git grep -n "_orchestrator.components" applications/ docs/` finds no instruction to read results that way
- [ ] 8.5 Add a changelog entry under *Changed* saying the applications read the result object; verify `just check` passes

## Workflow follow-up

- Release TANGO-core once the first pull request has merged, so that programs using TANGO-core can replace their CSV parsing with `summary_table` and `economic_summary`.
- Remove `unrecorded_final` from the result object when the separate task "always record the last accepted step" has landed.
- Delete `tests/regtest/legacy_results_export.py` and the test that compares against it (`test_files_are_what_was_written_before_a_run_returned_a_result`) once the first pull request has merged. They are there to show once that the files did not change.
- Archive the change after both pull requests have merged.
