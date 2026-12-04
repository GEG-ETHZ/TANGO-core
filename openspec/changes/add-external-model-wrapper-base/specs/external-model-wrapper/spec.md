# Spec Delta

## Purpose

States the lifecycle every wrapper of an external model follows, the backend interface through which it reaches its model, the messages it exchanges, and what a component holding a wrapper does with it.

## ADDED Requirements

### Requirement: One lifecycle for every wrapper

Every wrapper of an external model SHALL derive from the external-model base class, which SHALL run the lifecycle: the setup check, the model's start, trials, and accept. The wrapper SHALL implement only its hooks: choosing its backend, comparing the model's settings with TANGO's, and checking a trial's result.

#### Scenario: A second model

- **WHEN** a new external model is wrapped
- **THEN** its wrapper implements the three hooks and inherits the lifecycle, without copying code from `RaftWrapper`

### Requirement: Every model is reached through one backend interface

A wrapper SHALL reach its model only through a backend implementing `ModelBackend`: `describe`, `start`, `trial` and `commit`. A model's backends SHALL live in its wrapper module, the only module that imports the model's package.

#### Scenario: RAFT

- **WHEN** `RaftWrapper` runs a trial
- **THEN** it calls the RAFT backend's `trial`, and no module other than `raft_wrapper.py` imports `geg_raft`

#### Scenario: Stand-in backend

- **WHEN** the backend conformance tests run against the RAFT backend on `FakeRaftModel` and against the stand-in backend
- **THEN** both pass the same tests

### Requirement: Messages are typed, finite and in the model's terms

The messages a wrapper exchanges with its backend SHALL be frozen pydantic models that carry temperature, in SI units. A message SHALL reject a non-finite value when it is built.

#### Scenario: Non-finite result

- **WHEN** a backend returns a trial result with a non-finite outlet temperature
- **THEN** building the result message fails, the trial fails, and no trial is pending

#### Scenario: Schema from the messages

- **WHEN** the JSON Schema of the subsurface loop's trial inputs is generated
- **THEN** it lists the mass rate and temperature at `injection_wellhead` and the pressure at `production_wellhead`

### Requirement: The model's configuration is checked, never changed

When the workflow is built, the backend SHALL report the model's effective settings, and the wrapper SHALL compare them with TANGO's and raise `ConfigError` on a mismatch. The backend SHALL change only values TANGO owns, and SHALL NOT start the model.

#### Scenario: Template disagrees with the site

- **WHEN** RAFT's template gives a rock density different from `common.rock_density`
- **THEN** building the workflow raises a `ConfigError` naming both values, and RAFT is not started

### Requirement: The model starts on the first trial

The base class SHALL start the model through the backend's `start` on the first trial, not before.

#### Scenario: Validating a config

- **WHEN** a config with an external model is validated without being run
- **THEN** the model is never started

### Requirement: A trial starts from the accepted state

A trial SHALL run from the accepted time over the given step length, starting from the accepted state. The caller SHALL NOT pass a start time. Repeating a trial SHALL NOT advance the accepted time.

#### Scenario: Repeated trial

- **WHEN** the same inputs are solved twice in one interval, with a trial on other inputs between them
- **THEN** both results are equal and the accepted time is unchanged

### Requirement: A failed trial leaves nothing to accept

A trial that fails, in the backend or in the wrapper's check of its result, SHALL raise a `TangoError` and SHALL leave no trial pending.

#### Scenario: Interface check fails after the model solved

- **WHEN** RAFT returns an outlet mass rate outside its tolerance of the inlet's
- **THEN** the trial raises a `ConfigError`, and a following `accept` raises `RuntimeError`

### Requirement: Accept commits the last successful trial once

`accept` SHALL commit the last successful trial through the backend, advance the accepted time by that trial's length, and write `trial_solves` and `solve_seconds` on the wrapper's state. Without a pending trial it SHALL raise `RuntimeError`.

#### Scenario: Three trials, one accept

- **WHEN** a one-year step is solved three times and then accepted
- **THEN** the accepted time advances by one year, and `trial_solves` is 3

### Requirement: Each wrapper declares its trial mode

Each wrapper class SHALL declare its trial mode. A component holding a `repeatable` wrapper SHALL set `keeps_external_state`.

#### Scenario: RAFT

- **WHEN** a `grouped_subsurface` component with variant `raft` is built
- **THEN** its wrapper's trial mode is `repeatable` and the component's `keeps_external_state` is `True`

### Requirement: Output files

`set_output_dir` SHALL be accepted only before the first trial. Without it, the model's files SHALL go to a temporary directory that is removed when the process exits.

#### Scenario: Output directory set too late

- **WHEN** `set_output_dir` is called after the first trial
- **THEN** it raises `RuntimeError`

#### Scenario: No output directory

- **WHEN** no output directory is set and the run finishes
- **THEN** none of the model's files remain

### Requirement: RAFT keeps its results

Moving `RaftWrapper` onto the base class SHALL NOT change any value in `results.yml` from `templates/AGS_ORC_electric_raft.yml`, except wall-time fields.

#### Scenario: The RAFT example before and after

- **WHEN** `templates/AGS_ORC_electric_raft.yml` is run on `main` and on this change
- **THEN** every value in `results.yml` is equal, except `solve_seconds`
