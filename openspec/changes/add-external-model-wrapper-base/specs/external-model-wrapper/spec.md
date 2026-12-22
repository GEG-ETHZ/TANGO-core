# Spec Delta

## Purpose

States the lifecycle every wrapper of an external model follows, the port through which it reaches its model, and what TANGO checks and records for a subsurface-loop model.

## ADDED Requirements

### Requirement: One lifecycle for every wrapper

Every wrapper of an external model SHALL derive from `ExternalModelWrapper`, which SHALL run the lifecycle: the check of the model's settings, the model's start, trials, and accept. The wrapper SHALL implement only its hooks: choosing its backend, checking the model's settings, checking a trial's result, and recording a trial and an accepted trial.

#### Scenario: Two wrappers, one set of lifecycle tests

- **WHEN** the tests in `tests/unit/test_model_wrapper_lifecycle.py` run against `ExternalLoopWrapper` on a stand-in loop module (`tests/profiled_loop.py`) and against the stand-in wrapper in `tests/stand_in_wrapper.py`
- **THEN** both pass the same tests

### Requirement: Every model is reached through one port

A wrapper SHALL reach its model only through a backend implementing `ModelBackend`: `describe`, `start`, `trial` and `commit`. A subsurface-loop wrapper SHALL also read the model's diagnostics through `LoopModelBackend.diagnostics`. tango-core's source SHALL NOT import a module's package by name.

#### Scenario: Two backends, one set of conformance tests

- **WHEN** the tests in `tests/unit/test_model_backend_conformance.py` run against the stand-in loop backend and against a stand-in loop module (`tests/profiled_loop.py`), reached in process
- **THEN** both pass the same tests

#### Scenario: No module named in tango-core

- **WHEN** `src/tango_core/` is searched for `geg_raft` or `tango_raft_module`
- **THEN** neither is found

### Requirement: Messages are the kind's contract

The messages a wrapper exchanges with its backend SHALL be the messages of its kind's contract in `tango_module_sdk.contract`. An in-process adapter SHALL raise `ModuleContractError` when a module answers with anything else.

#### Scenario: A plant answers too few results

- **WHEN** a surface-plant module in tango-core's process answers fewer results than it was given operating points
- **THEN** `ModuleContractError` is raised

### Requirement: The model's settings are checked when the workflow is built

When the workflow is built, the backend SHALL report the model's settings for TANGO's setup, without starting the model, and the wrapper SHALL raise `ConfigError` if they disagree with TANGO's config. The message SHALL name each disagreeing setting by the key in the module's own config when the module reports it.

#### Scenario: Template disagrees with the site

- **WHEN** a loop module's template gives a rock density different from `common.rock_density`
- **THEN** building the workflow raises a `ConfigError` naming the module's own key for the rock density, and the model is not started

### Requirement: The model starts on the first trial

The base class SHALL start the model through the backend's `start` on the first trial, and not before.

#### Scenario: Prepared and not yet solved

- **WHEN** a wrapper has been prepared and no trial has run
- **THEN** the model has not started

### Requirement: A trial starts from the accepted state

A trial SHALL run from the accepted time over the given step length, starting from the accepted state. The caller SHALL NOT pass a start time. Repeating a trial SHALL NOT advance the accepted time.

#### Scenario: Repeated trials

- **WHEN** one interval is solved several times before it is accepted
- **THEN** every trial starts at the accepted time

#### Scenario: Same inputs after other trials

- **WHEN** a backend runs the same inputs before and after a trial on other inputs, with no commit between them
- **THEN** both results are equal

### Requirement: A failed trial leaves nothing to accept

A trial that fails, in the backend or in the wrapper's check or record of its result, SHALL raise an error and SHALL leave no trial pending. The model's committed state SHALL be unchanged.

#### Scenario: The model fails

- **WHEN** a trial fails in the model
- **THEN** a following `accept` raises `RuntimeError`

#### Scenario: A statistic takes the name of a TANGO record

- **WHEN** a loop module reports a statistic named like one of TANGO's own records of the loop, such as `P_inlet`
- **THEN** the trial raises `ConfigError` and leaves nothing to accept

### Requirement: Accept commits the last successful trial once

`accept` SHALL record what the model reports about the pending trial, commit it through the backend, advance the accepted time by that trial's length, and write `trial_solves` and `solve_seconds` on the wrapper's state. Without a pending trial it SHALL raise `RuntimeError`.

#### Scenario: Several trials, one accept

- **WHEN** a step is solved several times and then accepted
- **THEN** the accepted time advances by one step length, `trial_solves` counts the trials, and the counters restart at zero

### Requirement: Each wrapper declares its trial mode

Each wrapper class SHALL declare its trial mode from the contract's `TrialMode`. A component holding a `repeatable` wrapper SHALL set `keeps_external_state`.

#### Scenario: The loop

- **WHEN** a `grouped_subsurface` component with variant `external` is built
- **THEN** its wrapper's trial mode is `repeatable` and the component's `keeps_external_state` is `True`

### Requirement: Output files

`set_output_dir` SHALL be accepted only before the first trial. Without it, the model's files SHALL go to a temporary directory that is removed when the process exits.

#### Scenario: Output directory set too late

- **WHEN** `set_output_dir` is called after the first trial
- **THEN** it raises `RuntimeError`

#### Scenario: No output directory

- **WHEN** a loop module runs in process with no output directory set
- **THEN** none of the model's files are kept

### Requirement: Mass is conserved around the loop

In every trial, the mass rate at both wellheads SHALL agree with the loop's within the relative tolerance the module reports (`mass_rate_rel_tol`). A larger difference SHALL raise `ConfigError` naming the time window.

#### Scenario: The model's own tolerance

- **WHEN** a loop module loses mass between its wellheads by more than the tolerance it reports
- **THEN** the trial raises `ConfigError`, and a smaller loss within its tolerance passes

### Requirement: A liquid-only model keeps its outlet liquid

For a module that reports `liquid_only`, a production outlet that is not compressed liquid SHALL raise `SaturationError`. For any other module, the phase of the outlet SHALL NOT be checked.

#### Scenario: Boiling outlet

- **WHEN** a loop module's production outlet boils
- **THEN** the trial raises `SaturationError` if the module reports `liquid_only`, and passes otherwise

### Requirement: The model's own records are kept under its names

The loop wrapper SHALL record the model's statistics of each accepted trial under the model's own names and units, with NaN for a timestep that lacks one, and the model's profile along the well when the model reports one. A model without a profile SHALL record its wellhead values and empty node lists.

#### Scenario: Statistics

- **WHEN** a loop module reports statistics in some timesteps and not in others
- **THEN** each statistic is a column under its name with its unit, NaN where it was not reported

#### Scenario: No profile along the well

- **WHEN** a loop module reports no profile along the well
- **THEN** its wellhead values are recorded, its node lists are empty, and its phase diagram draws the loop from its inlet to its outlet

### Requirement: A module's errors become TANGO's errors

A module's configuration, convergence and physics failures SHALL become `ConfigError`, `ConvergenceError` and `ComponentSolveError`, with the module's message, both in tango-core's process and over REST. Any other exception raised in tango-core's process SHALL propagate unchanged.

#### Scenario: A module reports a convergence failure

- **WHEN** a module in tango-core's process raises its contract's convergence error
- **THEN** tango-core raises `ConvergenceError` with the module's message

### Requirement: RAFT keeps its results

Moving RAFT into its module SHALL NOT change any value of the RAFT example's results, except wall-time fields, the loop's wall friction and the values that follow from it. The loop's wall friction SHALL be worked out from the well profile the module reports, at the loop's one mass rate, since the contract carries no mass rate per element. The records of the loop model MAY move under `loop_model:`, and RAFT's values per element and internal timestep sizes MAY be dropped.

#### Scenario: The RAFT example before and after

- **WHEN** `templates/AGS_ORC_electric_raft.yml` is run on `main`, and on this change with RAFT's module, with the same RAFT release
- **THEN** every value both runs record is equal, except `solve_seconds`, the loop's friction and the surface plant's CAPEX that follows from it
- **AND** the loop's friction differs by no more than RAFT's solver tolerance on the mass rate allows (at most 1.2e-5 relative with RAFT v0.2.1)
