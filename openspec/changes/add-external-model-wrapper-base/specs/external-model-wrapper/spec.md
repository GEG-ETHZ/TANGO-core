# Spec Delta

## Purpose

States the lifecycle every wrapper of an external model follows, and what a component holding one does with it.

## ADDED Requirements

### Requirement: One lifecycle for every wrapper

Every wrapper of an external model SHALL derive from the external-model base class and SHALL implement only its model's hooks: the setup check, starting the model, running one trial, and committing a trial.

#### Scenario: A second model

- **WHEN** a new external model is wrapped
- **THEN** its wrapper implements the four hooks and inherits `prepare`, `solve`, `accept` and `set_output_dir`, without copying code from `RaftWrapper`

### Requirement: The model's configuration is checked, never changed

`prepare` SHALL compare the model's own configuration with TANGO's when the workflow is built, and SHALL raise `ConfigError` on a mismatch. It SHALL change only values TANGO owns, and SHALL NOT start the model.

#### Scenario: Template disagrees with the site

- **WHEN** RAFT's template gives a rock density different from `common.rock_density`
- **THEN** building the workflow raises a `ConfigError` naming both values, and RAFT is not started

### Requirement: The model starts on the first trial

The base class SHALL start the model on the first `solve`, not before.

#### Scenario: Validating a config

- **WHEN** a config with an external model is validated without being run
- **THEN** the model is never started

### Requirement: A trial starts from the accepted state

`solve` SHALL run one trial from the accepted time over the given step length, starting from the accepted state. The caller SHALL NOT pass a start time. Repeating a trial SHALL NOT advance the accepted time.

#### Scenario: Repeated trial

- **WHEN** the same inputs are solved twice in one interval, with a trial on other inputs between them
- **THEN** both results are equal and the accepted time is unchanged

### Requirement: A failed trial leaves nothing to accept

A trial that fails, in the model or in TANGO's checks after it, SHALL raise a `TangoError` and SHALL leave no trial pending.

#### Scenario: Interface check fails after the model solved

- **WHEN** RAFT returns an outlet mass rate outside its tolerance of the inlet's
- **THEN** `solve` raises a `ConfigError`, and a following `accept` raises `RuntimeError`

### Requirement: Accept commits the last successful trial once

`accept` SHALL commit the last successful trial, advance the accepted time by that trial's length, and write `trial_solves` and `solve_seconds` on the wrapper's state. Without a pending trial it SHALL raise `RuntimeError`.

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
