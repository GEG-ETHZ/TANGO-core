# Design

## Context

See `proposal.md` for the motivation. This section holds only what shapes the approach.

After a run, the result is spread over the live component objects. A component class holds its config fields, its `state`, its `history`, its `outlet` and `outlet_history`, its `time_history` and its `sizing` side by side. The economic values sit in the economic component's `state`, and a shut-in on the orchestrator. `Workflow.to_dict()` dumps all of it as one nested dict in which config and results are interleaved per component.

Three writers read that live workflow through private attributes:

- `results_export.write_results` writes `<stem>.results.yml` (the dump), `<stem>.smry.csv` (scalar series over time) and `<stem>.econ.csv` (the economic state).
- `phase_diagrams.write_phase_diagrams` draws one diagram per working fluid.
- `results_export.keep_external_outputs` tells a RAFT subsurface where to keep its own files. It runs before the run, because RAFT writes them during it.

What the workflow holds today repeats itself. Measured on `templates/hydro_sf_electric.yml`:

| Stored today | Is |
|---|---|
| `outlet_history` (`mass_rate`, `P`, `h`) | the history fields `mass_rate`, `P_outlet`, `h_outlet` again |
| `outlet` | the last entry of `outlet_history` |
| `state` | the last entry of every `history` field, when every step is recorded |
| `shut_in_time`, `operating_fraction` in the economic state | computed from the shut-in and the run's time span |

Every state class in `components/` declares `mass_rate`, `P_outlet` and `h_outlet`, so the first row can hold for every component type.

Constraints:

- The written files must not change, for any template.
- `tango_core.config` loads no solver, and a test enforces it. The result object should be readable just as cheaply.
- The units of result fields live in `FIELD_UNITS` inside `results_export.py`. Nothing but the CSV writer can reach them.
- Components may record on different time grids, and a component's `save_interval` may thin its recording or switch it off. Sizing totals cover every accepted step regardless.

## Goals / Non-Goals

**Goals:**

- One object that is the result of a run, complete enough that every writer works from it alone.
- The object is a snapshot: valid after the workflow is gone or has run again, and treated as read-only.
- Each fact stored once; everything else computed by a pure function.
- The object goes to plain data (dicts, lists, numbers, strings) and to JSON, and it can describe the shape of that JSON, so that a calling program can pass it on.
- Reading the object needs no solver library.

**Non-Goals:**

- Typed attribute access to single fields (`series.T_outlet`). See D7.
- Changing what a run records. Always recording the last step is a separate task.
- Reading a result back from a file.
- Units for config values. The units table covers what a run records, not what the config sets.
- A stable JSON schema for the result. The object can be turned into plain data, but this change does not version that form.

## Decisions

### D1. `run()` returns the result; the result is built once, at the end of the run

`Workflow.run()` builds the result after `finalize()` and returns it. It does not keep a reference, so a caller that discards the return value pays only for the copy.

*Alternative: a separate `wf.result()` call.* It would let a caller skip the copy, but it would also let a caller take the result of a workflow that has not run, or take it twice in different states. A run has exactly one result, and returning it says so.

*Cost.* Building the result copies every series once. Measured on five templates at full length, it adds 1.6 to 6.3 ms to a run of 250 to 1630 ms, which is 0.4% to 0.6% (table under Risks). That is small enough for optimisation loops, so the result is built eagerly.

### D2. A frozen structure of plain values

The result is a small set of frozen pydantic models, like the config classes of TANGO-core (`extra="forbid", frozen=True`). Lookups by name are plain dicts, series are tuples, and values are plain Python floats, ints, bools and strings. No `LockedState` wrapper and no component object appears in it.

```
RunResult
  config               Mapping          resolved config, plain data
  components           Mapping[str, ComponentResult]
  economics            Mapping[str, Quantity] | None    value and unit
  shut_in              ShutIn | None
  period               (start, end)     the time the run was planned to cover, in seconds
  external_outputs     Mapping[str, Path]
  tango_core_version   str

ComponentResult
  time                 TimeAxis                     t_start, dt per recorded step
  series               Mapping[str, Series]         by field name
  sizing               Mapping[str, Mapping]        the running totals, as plain numbers
  unrecorded_final     Mapping[str, value] | None   see D5
  parts                Mapping[str, PartResult]     see D4

PartResult
  kind                 segment | equipment
  series               Mapping[str, Series]
  unrecorded_final     Mapping[str, value] | None   see D5
  fluid                str | None                   for a point inside the surface plant
  parts                Mapping[str, PartResult]

Series
  unit                 str
  values               tuple of scalars, or tuple of tuples (one profile per step)
```

`ShutIn` is today's frozen class, moved into the result module so that reading a result loads no orchestrator. The sizing totals are stored as plain numbers for the same reason: `RunningMean` stays with the cost code.

`period` is there because the operating fraction needs the planned start and end of the run, and nothing else in the result gives them without repeating the time-stepping logic.

A part has a `kind`. A *segment* is a sub-unit with a model of its own: a well segment of a grouped subsurface, or an external simulator. *Equipment* is a point inside the surface plant. The summary table and the rebuilt dump treat the two differently (D8, D9).

*Why not keep the components' own history dataclasses in the result.* They are built to be appended to, with list fields, so a result holding them would not be immutable. Freezing copies of them would need a frozen twin of each class.

*Why pydantic models and not dataclasses.* The rest of TANGO-core describes its data with pydantic, so the result follows the same pattern and a reader meets one kind of class. It also gives the JSON form of a result (`result.model_dump_json()`), the schema of that form (`RunResult.model_json_schema()`) and reading the JSON back with a check (`RunResult.model_validate_json(...)`) without code of our own.

Dataclasses were the first choice, on the argument that pydantic would spend time checking data TANGO-core has just produced. Measured, that check costs 0.2 to 0.6 ms on runs of 270 to 1650 ms (six templates at full length, 4 000 to 21 000 stored values), which is below 0.1% of a run. The argument does not hold, so consistency decides.

*Immutability is a convention, not enforced all the way down.* A frozen pydantic model refuses assignment to its own fields, and a series is a tuple. The lookups by name (`components`, `series`, `parts`, `economics`, `config`) are plain dicts, which Python lets anyone change. A first version wrapped them in a read-only mapping class of our own, which also listed the existing names when a name was not found. It was dropped as more machinery than the need justifies: the result shares nothing with the workflow, so a caller who changes it only changes their own copy. A wrong name now raises Python's plain `KeyError`.

Two details follow from the choice. Assigning to a field raises pydantic's `ValidationError`, and assigning to an entry of a series raises `TypeError`. And JSON has no infinity or not-a-number, so pydantic writes them as `null`; `to_plain(result)` keeps them as floats for a caller that wants to treat them itself.

For a type checker a stored value is `Any`, so that code reading a result can compute with it without first narrowing it from five possible types. pydantic checks against the precise types (bool, int, float, string or nothing, or a tuple of those), and the schema names them.

### D3. Config and results are separate sections

`config` is the dict a `Workflow` can be built from: `title`, `description`, `common`, `layout`, `sim_config`, `components` and `economic`, each component's block holding its `type`, its `variant` and its config fields only. Everything a run produced lives under `components`, `economics` and `shut_in`.

The surface plant's `power_plant` graph and the fluid settings in `common` are config. The phase diagram reads them from `config`.

*Alternative: keep today's interleaved layout.* It would make `results.yml` a direct dump, but every reader would have to know which keys of a component are inputs. Splitting them once, when the result is built, moves that knowledge to one place. `to_config_dict` (D8) puts the two back together for the file.

### D4. Nested results are parts

Three things hold results inside a component today, each in its own layout: `GraphSurfaceHistory.node_history` is a dict by node and quantity, a grouped subsurface has three segment objects with their own histories, and a RAFT subsurface has `raft.history`. In the result, each becomes a named part with `series`, sharing its component's time axis.

A series is then only ever a scalar per step or a profile per step. No nested dict remains inside a series, which is what made `node_history` unfit for the summary table.

Parts may hold parts, so the structure does not have to change if the surface plant's equipment is modelled with sub-units later.

*The fluid of a point inside the plant.* A binary plant has two fluids, and the phase diagram draws one chart per fluid. Which fluid flows at a point is known only to the plant's live TESPy network: the config names a secondary fluid on the one node that introduces it, and every node downstream inherits it. The nested dump does not hold it either. So the surface plant reports it when the run ends (`GraphSurface.node_fluids`), and each equipment part stores it. Deriving it from the config would repeat what the plant model already knows.

*Naming.* The surface plant's parts keep the node names of its graph, including port suffixes such as `separator:out1`. This change calls them "parts" and "equipment", not "nodes", because "node" is easily read as a component of the circuit, such as a well or the reservoir, while these are points inside one component.

### D5. Each fact once, with two deliberate exceptions

Dropped from the stored record, and computed instead:

| Not stored | Computed as |
|---|---|
| `t_end` | `t_start + dt` |
| `outlet_history` | the series `mass_rate`, `P_outlet`, `h_outlet` |
| `outlet` | the last value of those three |
| `state` | the last value of every series |
| `shut_in_time` | `shut_in.time`, or infinity |
| `operating_fraction` | the shut-in time over the run's time span, or 1 |

Kept although they overlap with the series in the default case:

- **`sizing`** is always stored. Its totals cover every accepted step, and they are fed from quantities that are not guaranteed to be recorded fields. They are what the costs were sized on.
- **`unrecorded_final`** is stored only for a component whose last accepted step was not recorded (`save_interval` above 1, or `null`). Its state after that step exists nowhere in its series, and `results.yml` contains it. The field is `None` for every other component. Its name says that it is a storage detail and not the place to read a final state: that is the function `final()`, which answers for every component. Once the separate task "always record the last step" lands, the field is removed and `final()` stays.

The economic values are stored as the economic model computed them, minus the two shut-in values. `net_power_W` there is a run mean after parasitic loads and could in principle be recomputed, but only by running the cost model again, which is not a simple aggregation.

### D6. A number that has a unit carries it, filled from one definition in TANGO-core

`FIELD_UNITS` moves out of `results_export.py` into a module that the result builder and the writers both import. Building a result looks up the unit of every field once and stores it where the numbers are: a series holds `unit` next to `values`, and an economic value is a `Quantity` with a `value` and a `unit`. A field without a unit fails the build, as it fails the CSV writer today.

The result has no units table of its own. So a single series, or one component, can be handed on and still says what its numbers mean. The summary table and the economic summary already attached a unit to each column and value; the stored form now does the same.

Every field has a series, also where nothing was recorded. A component with `save_interval: null`, and the equipment of a plant that recorded no step, get an empty series per field of their state. That gives the stored final state (D5) its units without a second place to keep them.

The definition in TANGO-core is still keyed by field name alone, so there a name must mean one unit everywhere. That holds today. The result itself no longer depends on it.

The table gains entries for the quantities of the surface plant's equipment: `T` (K), `p` (Pa), `m` (kg/s) and `h` (J/kg). The existing entry `ever_solved: bool` is not a unit; it stays so that the CSV header does not change, and is noted as a wart.

*Alternative: look units up in TANGO-core when needed, and store none.* A stored or transmitted result would then need the right TANGO-core version to be understood, and a later unit change would silently reinterpret old numbers.

*Alternative: one units table per result, keyed by field name.* This was the first choice, because it stores each unit once. It was dropped for three reasons. A series or a component passed on alone lost its units. The economic values and the final state are not series, so they needed the table while the summaries carried units themselves, which made two mechanisms. And the table forced one unit per field name across all components. A unit per series repeats `K` a few hundred times in a result, a few kilobytes, and the copies cannot drift apart because all of them come from the one definition when the result is built.

### D7. The structure is typed; components, parts and fields are read by name

`RunResult`, `ComponentResult`, `PartResult`, `TimeAxis`, `Series`, `Quantity`, `ShutIn`, `SummaryTable` and `Column` are typed classes. Which component, which part and which field is a string key: `result.components["reservoir"].series["T_outlet"]`. A missing key raises a `KeyError`, as for any dict.

*Alternative: a typed result class per component type.* Four reasons against it:

- A component is looked up by a name from the YAML, so a type checker cannot know its class. That is already so today: `components` is `dict[str, FlowComponent]`, `FlowComponent` declares no `history`, and neither `applications/` nor the tests are type-checked. Typed fields would only pay off after an explicit narrowing step in every script.
- Each component type already lists its fields twice, in its state and its history class. A frozen result class would be a third list to keep in step.
- Reading plain data back into typed classes needs a registry of classes, which lives with the components and loads the solver.
- Part names come from the config and cannot be attributes.

A typed view can be added later on top of the stored form.

### D8. Summaries and files are functions over the result

All in the result module, all pure: each takes the result, or one block of it, as its argument, only reads it, and returns a value.

They are functions and not methods of the result classes, so that the two kinds of value look different in the calling code. What is read with a dot (`result.shut_in`, `component.series`) is stored. What is returned by a call (`operating_fraction(result)`) is computed. A method or property would hide which is which. It also lets `final`, `outlet` and `mean` take a component or one of its parts without a shared base class, and it keeps the classes to their fields.

*Alternative considered:* methods or read-only properties on the classes. They are easier to find through an editor's completion, and they can hide a storage detail, which functions over public fields cannot. The stored final state is such a detail (D5). It is handled by its name, `unrecorded_final`, and it goes away with a later task, so it does not justify a second style. If more such cases appear, the rule to move to is: a view of one object that needs no argument becomes a property, and everything that builds a new structure or needs several objects stays a function.

```
t_end(component.time)        step end times
final(component)             the stored final state, or the last value of every series
outlet(component)            mass_rate, P_outlet, h_outlet
operating_fraction(result)
mean(component, field)       time-weighted mean
summary_table(result)        time column plus (name, unit, values) per scalar series
economic_summary(result)     (name, unit, value) per economic value, plus shut_in_time and operating_fraction
to_config_dict(result)       today's nested layout, config and results interleaved
```

The writers become thin:

```
<stem>.results.yml   yaml dump of to_config_dict(result)
<stem>.smry.csv      csv of summary_table(result)
<stem>.econ.csv      csv of economic_summary(result)
phase diagram        result.config (plant graph, fluid) + the surface plant's parts + the other components' series
```

`summary_table` covers each component's own scalar series and those of its segment parts, which is what `<stem>.smry.csv` holds. With `equipment=True` it adds the series of the surface plant's equipment. The default keeps the CSV file unchanged.

`summary_table` is the one place that lines up components on different time grids. It keeps today's rule: a value sits in the row of its step's end time, rounded to six decimals of a second, and a series without a step ending there has no value. The phase diagram has its own way of matching time grids today (`_covering_indices`); it keeps that behaviour, moved onto the result's time axes, so that the diagram does not change. Unifying the two is not part of this change.

`summary_table` and `economic_summary` are what a calling program uses in place of parsing the CSV files.

### D9. `to_config_dict` rebuilds the content of today's dump, in its own key order

`to_config_dict` writes, per block, the config keys first (with nested blocks in place) and then what the run produced: `time_history`, `sizing`, `outlet`, `outlet_history`, `state`, `history`. It regenerates `outlet`, `outlet_history` and `state` from the series (or from `final`), turns equipment parts back into `node_detail` and `node_history` and segment parts back into nested blocks, and writes `shut_in_time` and `operating_fraction` back into the economic state, after `net_thermal_W`, where the economic model keeps them.

The content equals `Workflow.to_dict()`. The key order within a block does not: today's dump follows the field order of the component classes, which is irregular. A pumped production well lists `pump_efficiency` after `history`, a grouped subsurface lists its segments after its own results, and a state's keys are ordered differently from its history's.

*Alternative: reproduce today's order exactly.* A first implementation did, by storing every block's key order in the result. That made the file identical byte for byte, at the price of a record in the result object that is formatting and not a result. Key order carries no meaning in YAML and `Workflow.from_file` does not depend on it, so the record was dropped.

The two CSV files stay identical byte for byte. Their column order follows the order of the series and of the economic values, which the result keeps.

*How it is checked.* A test runs every template at three recording settings and compares the files written from the result with the ones a frozen copy of the previous writers produces from the live workflow: the CSV files byte for byte, the results file by content. Stored golden files were not used, because the last digit of a float differs between Python versions. The frozen copy and that test are deleted after the merge; they are there to convince us once.

### D10. The writers take only the result

`write_results(result, save_dir, stem)` and `write_phase_diagrams(result, save_dir, stem, config)`. Neither accepts a `Workflow`; passing one raises a `TypeError` that says to pass what `run()` returned. There is no deprecation period, because one object must be the only way in.

`keep_external_outputs(wf, save_dir, stem)` keeps taking the workflow. It configures the run, and it has to act before the run starts. The folders it sets end up in `result.external_outputs`, read from the RAFT components when the result is built.

### D11. Where the code lives

A new module `tango_core/results.py` holds the result classes, the builder (`build_result`, called by `run()` with the workflow's nested dump) and the functions of D8. The units table sits in `tango_core/core/units.py`. `results_export.py` keeps only file writing.

Nothing in the module imports from `components`, `orchestrators` or `workflows`. The builder works on the nested dump, which is plain data, so it needs no component class either. A test in the style of `tests/unit/test_config_is_light.py` checks that importing the result classes and functions loads no solver library.

### D12. Two pull requests

1. Result object, builder, units module, functions, both writers, command line, docs, changelog.
2. `applications/` and `tests/` read through the result object.

After the first, the workflow's private attributes still exist and the scripts still work, so the second is mechanical and cannot change behaviour.

## Risks / Trade-offs

- **`results.yml` changes its key order** → Its content is the same and it loads as before (D9). The changelog says so, for anyone who compares result files as text.
- **A component type whose `outlet` does not equal its `mass_rate`, `P_outlet` and `h_outlet` series** → Building a result checks this for every block and raises if it does not hold, so a value can never be dropped silently. It holds for every template, including the grouped subsurface and RAFT.
- **Nothing checks the exact bytes of the CSV files once the comparison test is deleted** → Accepted. From then on the result object is the reference and the files are a view of it; the remaining tests check their content.
- **Building the result slows optimisation loops** → An optimisation runs the same config thousands of times and reads only a few numbers from each run, so it pays for a result it mostly does not use. Measured per run, at full length, as the time to dump the workflow and build the result against the time of `run()`:

  | Template | One run | Building the result | Share |
  |---|---|---|---|
  | `EGS_electric` | 251 ms | 1.6 ms | 0.6% |
  | `hydro_sf_electric` | 397 ms | 2.2 ms | 0.6% |
  | `hydro_ORC_electric` | 905 ms | 3.3 ms | 0.4% |
  | `AGS_ORC_electric` | 989 ms | 6.2 ms | 0.6% |
  | `AGS_ORC_electric_grouped_subsurface` | 1632 ms | 6.3 ms | 0.4% |

  The optimisation scripts run at most 45 designs for 200 generations, which is 9 000 runs. For `AGS_ORC_electric` that is 148 minutes of computing, to which building the results adds 56 seconds. The scripts spread the runs over 45 processes, so on the clock it is about one second more on a little over three minutes. The share stays the same for longer runs, because both the solve and the result grow with the number of steps. If a use ever needs it, the fallback is a result built only when first read, behind the same interface.
- **Breaking `write_results` and `write_phase_diagrams` for outside callers** → Both raise a clear error when given a workflow, and the changelog names the new call. A caller that pins an earlier release keeps working until it adopts the new call.
- **Reading by name catches a typo only at run time** → The `KeyError` names the missing key, and `list(result.components)` shows what is there. A typed view can follow (D7).
- **`unrecorded_final` is a special case that will be removed** → It is `None` unless a component thins its recording, which no template does. The task that always records the last step removes it; `final(component)` keeps working either way.
- **A stored result outlives a unit definition** → Every series and economic value carries its own unit (D6), so its numbers keep their meaning.
- **Two ways of matching time grids remain** (the summary table and the phase diagram) → Kept on purpose so that neither output changes. Noted for a later clean-up.

## Migration Plan

1. Add the units module, the result classes, the builder and the functions, with their tests. Nothing uses them yet.
2. Keep a copy of the current writers in the tests, and compare the new files with theirs for every template.
3. Switch `write_results`, `write_phase_diagrams` and the command line to the result; make `run()` return it. The comparison must pass.
4. Update the docs and the changelog; release.
5. Second pull request: move `applications/` and `tests/` to the result object.
6. Programs that use TANGO-core can move to the new release and replace their CSV parsing with `summary_table` and `economic_summary`.

Rollback is a revert of the pull request in question. No stored data and no file format changes.

## Open Questions

- Should the plain-data form of the result get a version field, so that a program that stores results can tell forms apart later? It can be added without changing anything here.
- Should the summary table and the phase diagram share one rule for matching time grids? Deferred, because any change there alters an output.
