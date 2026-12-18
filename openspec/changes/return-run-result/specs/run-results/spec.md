# Spec Delta

## Purpose

Gives a run a result that a program can hold: one object with the complete record of the run, from which every summary and every result file is produced.

## ADDED Requirements

### Requirement: A run returns its result

`Workflow.run()` SHALL return a result object that holds the complete record of that run. Running SHALL write no file.

#### Scenario: A run from Python

- **WHEN** a program builds a `Workflow` from a config and calls `run()`
- **THEN** the call returns a result object, and no file has been written

#### Scenario: A caller that ignores the return value

- **WHEN** existing code calls `wf.run()` and discards what it returns
- **THEN** it behaves as it did before this change

#### Scenario: A run that fails

- **WHEN** `run()` raises a `TangoError`
- **THEN** no result object is returned

### Requirement: The result is a snapshot

The result object SHALL be independent of the workflow that produced it. Assigning to one of its fields SHALL raise an error. Its lookups by name are plain dicts; leaving them unchanged is a convention and is not enforced.

#### Scenario: The workflow runs again

- **WHEN** a workflow is run, its result is kept, and the workflow is run a second time
- **THEN** the first result still holds the values of the first run

#### Scenario: An attempt to change a value

- **WHEN** code assigns to a field of the result, of a component or of a part, or to an entry of a series
- **THEN** an error is raised and the result is unchanged

### Requirement: The result keeps the config apart from what the run produced

The result SHALL hold the resolved config the run was built from, with every linked value filled in, in a section of its own. The sections that hold what the run produced SHALL contain no config value.

#### Scenario: Reading an input

- **WHEN** a program reads the reservoir depth of a run from its result
- **THEN** it finds it in the config section, and not among the reservoir's results

#### Scenario: A derived config value

- **WHEN** the config left a well's length out and TANGO-core derived it from the reservoir depth
- **THEN** the config section of the result holds the derived length

### Requirement: The result holds every component's recorded series

For every component of the circuit, by its name, the result SHALL hold the time axis of its recorded steps (the start and the length of each) and one series per recorded field. A series SHALL hold, per recorded step, either one value or one profile along the component.

#### Scenario: A scalar series

- **WHEN** a program reads the reservoir's outlet temperature from the result of a run that recorded 13 steps
- **THEN** it gets 13 values, and the reservoir's time axis has 13 entries

#### Scenario: A profile series

- **WHEN** a program reads the temperature along a numerical well with 20 cells
- **THEN** it gets one profile of 21 values for every recorded step

#### Scenario: Components that record at different times

- **WHEN** two components recorded a different number of steps
- **THEN** each has its own time axis, as long as its own series

### Requirement: Nested results are parts of their component

What a component holds inside it SHALL appear as named parts of that component: the three segments of a grouped subsurface, the values of an external simulator, and the equipment inside the surface plant. A part SHALL hold series like a component and SHALL share its component's time axis.

#### Scenario: Equipment inside the surface plant

- **WHEN** a program reads the temperature at the separator of a surface plant
- **THEN** it finds it as a series of the part named after that equipment, one value per recorded step of the surface plant

#### Scenario: Segments of a grouped subsurface

- **WHEN** a run has a grouped subsurface component
- **THEN** its injection well, horizontal well and production well are parts of it, each with its own series

#### Scenario: A component without anything inside

- **WHEN** a program asks a lumped reservoir for its parts
- **THEN** it gets none

### Requirement: Equipment inside the surface plant names its fluid

Each part that holds the fluid state at a point inside the surface plant SHALL name the fluid that flows there. Every other part SHALL name none.

#### Scenario: A binary plant

- **WHEN** a plant with a secondary working fluid has run
- **THEN** each of its recorded points names either the geofluid or the working fluid, as the plant's own model has it

#### Scenario: A well segment

- **WHEN** a program reads the fluid of a segment of a grouped subsurface
- **THEN** it gets none

### Requirement: The result stores each fact once

The result SHALL NOT hold a value that can be computed from other values it holds. In particular it SHALL NOT hold a step's end time, a second copy of a component's outlet values, or the shut-in time and the operating fraction among the economics.

#### Scenario: Outlet values

- **WHEN** a component recorded its mass rate, outlet pressure and outlet enthalpy
- **THEN** the result holds each of these series once

#### Scenario: A component that recorded every step

- **WHEN** a component recorded every step of the run
- **THEN** the result holds no separate final state for it

### Requirement: A final state is stored only where the series do not hold it

For a component whose last accepted step was not recorded, the result SHALL hold the component's state after that step. For every other component it SHALL hold none.

#### Scenario: Recording every third step

- **WHEN** a component with `save_interval: 3` ran 20 steps
- **THEN** the result holds that component's state after step 20, next to its 7 recorded steps

#### Scenario: Recording nothing

- **WHEN** a component with `save_interval: null` ran
- **THEN** the result holds its state after the last accepted step, and its series are empty

### Requirement: The result holds the sizing totals

For every component, the result SHALL hold the running totals its costs are sized on. They cover every accepted step, whatever the component's `save_interval`.

#### Scenario: Thinned recording

- **WHEN** the same config runs once with `save_interval: 1` and once with `save_interval: 3`
- **THEN** both results hold the same sizing totals

### Requirement: The result holds the economics

With an economic model, the result SHALL hold every value that model computed. Without one, the result SHALL hold no economics.

#### Scenario: A config with an economic block

- **WHEN** a config with an `economic:` block has run
- **THEN** the result holds the capital costs by category, their total, the levelized cost, the specific investment cost, the yearly operating cost and the mean net power and heat

#### Scenario: A config without an economic block

- **WHEN** a config without an `economic:` block has run
- **THEN** the result's economics are absent, and asking for the economic summary gives nothing

### Requirement: The result records a shut-in

When the plant stopped operating before the end of its lifetime, the result SHALL hold when and why: the time, the reason, and the temperature of the produced fluid then and in the first interval. Otherwise it SHALL hold no shut-in.

#### Scenario: A plant that shuts in

- **WHEN** the produced fluid cools until the plant's net power turns negative in interval 14 of 20
- **THEN** the result holds a shut-in with the start time of that interval and the reason, and every series ends with the last interval the plant operated in

#### Scenario: A plant that runs to the end

- **WHEN** the plant operates in every interval
- **THEN** the result holds no shut-in, and its operating fraction is 1

#### Scenario: A shut-in without an economic model

- **WHEN** a config without an `economic:` block shuts in
- **THEN** the result still holds the shut-in

### Requirement: Every series and every economic value carries its unit

Every series in the result SHALL hold its unit next to its values, and every economic value SHALL hold its unit next to its value. The units SHALL come from one table in TANGO-core, keyed by field name. A result SHALL NOT be produced with a field that has no unit.

#### Scenario: Reading a unit

- **WHEN** a program has only the series `T_outlet` of one component, without the result it came from
- **THEN** the series gives its unit, `K`

#### Scenario: Fields inside the surface plant

- **WHEN** the result holds series for the equipment inside the surface plant
- **THEN** the series of temperature, pressure, mass rate and enthalpy each give their unit

#### Scenario: An economic value

- **WHEN** a program reads the levelised cost of electricity from the result
- **THEN** it gets the value and its unit together

#### Scenario: A component that recorded no step

- **WHEN** a component ran with `save_interval: null`
- **THEN** each of its fields still has a series, without values and with its unit

#### Scenario: A new field without a unit

- **WHEN** a component records a field that no unit is defined for
- **THEN** producing the result fails with an error that names the field

### Requirement: The result says where an external simulator wrote its files

When an external simulator was told to keep its own output files, the result SHALL hold the folder of each such component, by component name. The contents of those folders are not part of the result.

#### Scenario: A RAFT subsurface with an output folder

- **WHEN** a run with a RAFT subsurface was given an output folder before it started
- **THEN** the result names that folder for that component

#### Scenario: No external output

- **WHEN** a run has no external simulator, or none was given an output folder
- **THEN** the result names no folder

### Requirement: The result holds the period the run was planned to cover

The result SHALL hold the start and the end of the time the run was planned to cover, in seconds, whether or not the plant operated to the end.

#### Scenario: A run that shuts in

- **WHEN** a run planned for 20 years shuts in at the start of year 14
- **THEN** the result's period still ends after 20 years

### Requirement: The result names the version that produced it

The result SHALL hold the version of TANGO-core that ran it.

#### Scenario: Tracing a result

- **WHEN** a program stores a result and reads it later
- **THEN** it can tell which TANGO-core version produced it

### Requirement: Derived values are functions of the result

TANGO-core SHALL offer functions that compute, from a result alone: the end time of each recorded step, a component's final state, a component's outlet values, the operating fraction, and the time-weighted mean of a series.

#### Scenario: The final state of a component that recorded every step

- **WHEN** a program asks for the final state of such a component
- **THEN** it gets the last value of each of its series

#### Scenario: The final state of a component with thinned recording

- **WHEN** a program asks for the final state of a component whose last accepted step was not recorded
- **THEN** it gets the stored state after that step

#### Scenario: The operating fraction after a shut-in

- **WHEN** a 20-year run shut in at the start of year 14
- **THEN** the operating fraction is 0.65

#### Scenario: The mean of an empty series

- **WHEN** a program asks for the mean of a series that recorded no steps, on a component or a part
- **THEN** it gets not-a-number (`nan`)

### Requirement: The summary table is a function of the result

TANGO-core SHALL offer a function that returns, from a result alone, one table of the scalar series of every component and of its segment parts: a time column of step end times in seconds, and per series its name, its unit and its values. Series that hold a profile per step SHALL be left out. A value SHALL sit in the row of its own step's end time, and a series with no step ending at a row's time SHALL have no value there.

#### Scenario: One time grid

- **WHEN** every component recorded the same 13 steps
- **THEN** the table has 13 rows and every series has a value in each

#### Scenario: Different time grids

- **WHEN** one component recorded every step and another every third
- **THEN** the table has a row for every step, and the second component's series have values only in the rows of the steps it recorded

#### Scenario: Reading without a file

- **WHEN** a program needs the names, units and values of a run's time series
- **THEN** it gets them from this function, without writing or parsing a file

### Requirement: The summary table includes the plant's equipment only on request

The summary table SHALL leave out the series of the equipment inside the surface plant unless the caller asks for them.

#### Scenario: Equipment on request

- **WHEN** a program asks for the table with the equipment of the surface plant
- **THEN** the table has, in addition, one column per scalar series of every piece of equipment, and without that request it has the columns of `<stem>.smry.csv`

### Requirement: The economic summary is a function of the result

TANGO-core SHALL offer a function that returns, from a result alone, every economic value by name, with its unit, together with the shut-in time and the operating fraction. Without a shut-in, the shut-in time SHALL be infinite.

#### Scenario: A run with economics and a shut-in

- **WHEN** a run with an economic model shut in at 409,968,000 s of a 20-year lifetime
- **THEN** the summary holds the economic values, a shut-in time of 409,968,000 s and an operating fraction of 0.65

### Requirement: Result files are written from the result

`write_results` SHALL take a result and write `<stem>.results.yml`, `<stem>.smry.csv` and, with economics, `<stem>.econ.csv`. It SHALL NOT need the workflow. Each file SHALL have the content it had before this change. The two CSV files SHALL be unchanged byte for byte; in `<stem>.results.yml` the order of keys within a block MAY differ.

#### Scenario: The same CSV files as before

- **WHEN** each template in `templates/` is run and its result files are written
- **THEN** `<stem>.smry.csv` and `<stem>.econ.csv` are byte for byte what TANGO-core wrote for that template before this change

#### Scenario: The same results file content as before

- **WHEN** each template in `templates/` is run and `<stem>.results.yml` is written
- **THEN** it holds the same keys and values as before this change, each block listing its config first and what the run produced after it

#### Scenario: Writing after the workflow is gone

- **WHEN** a program keeps only the result of a run and discards the workflow
- **THEN** it can still write the three files

#### Scenario: The full results file still loads

- **WHEN** `<stem>.results.yml` written from a result is loaded with `Workflow.from_file`
- **THEN** it loads as it did before this change

#### Scenario: No economics

- **WHEN** the result has no economics
- **THEN** no `<stem>.econ.csv` is written

#### Scenario: A workflow is passed

- **WHEN** a caller passes a `Workflow` where the result is expected
- **THEN** an error says to pass what `run()` returned

### Requirement: Phase diagrams are drawn from the result

`write_phase_diagrams` SHALL take a result and the display settings and write one diagram per working fluid of a `GraphSurface` surface plant. It SHALL NOT need the workflow. Each diagram SHALL show what it showed before this change.

#### Scenario: The same diagram as before

- **WHEN** the phase diagram of a template is written from its result
- **THEN** it holds the same node states, loop order, saturation dome and reference lines as before this change

#### Scenario: A surface plant without node detail

- **WHEN** the run's surface plant is not a `GraphSurface`
- **THEN** no diagram is written

### Requirement: The command line runs, then writes

`tango_core run --save-dir DIR` SHALL run the workflow, take the result, and write the result files and the phase diagrams from it. Its arguments, its files and its exit codes SHALL be as before this change.

#### Scenario: A run with a save directory

- **WHEN** `tango_core run templates/hydro_sf_electric.yml --save-dir out` finishes
- **THEN** `out` holds the same files as before this change, and the command prints the same `Wrote:` lines

#### Scenario: A run without a save directory

- **WHEN** the command runs without `--save-dir`
- **THEN** it writes no file

### Requirement: Results are read through the result object

Code in `applications/` and in the tests that reads what a run produced SHALL read it from the result object, and SHALL NOT read it from private attributes of the workflow.

#### Scenario: An application script

- **WHEN** an optimisation script needs the production temperature over time
- **THEN** it reads the series from the result that `run()` returned

#### Scenario: No private access for results

- **WHEN** `applications/` is searched for `_orchestrator` and `_economic`
- **THEN** no line reads a result through them
