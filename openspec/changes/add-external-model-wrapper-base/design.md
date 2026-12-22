# Design

## Context

- On `main`, `RaftWrapper` (`src/tango_core/external/raft_wrapper.py`) drives RAFT in tango-core's process. `RaftGroupedSubsurface` calls `raft.solve(inlet, step.dt, P_outlet)` on every pass of `SystemBCIteration`, and `raft.accept()` once per sync interval, from `accept_timestep()`, after the interval has converged.
- `add-revorc-coupling` (#158) couples RevORC as a surface plant: a stateless model, evaluated in batches of about 288 operating points per step, behind a backend protocol.
- `add-external-model-integration` (#159) sets the TANGO side of every coupling: how a coupling is agreed with a model's authors, the readiness of their package, and the checks at the interface.
- MOOSE's `WebServerControl` only steps forward (#162).
- The first version of this change (2026-12-01) proposed a base class, one backend interface and typed messages, with RAFT moved onto them in tango-core. The branch `exp/universal-connector-prototype` built that, then moved RAFT out of tango-core into a module and added a way to reach any module over REST. The module, with the RAFT example, then moved to URSON's repository (RAFT renamed), so tango-core ships no module. This version describes what the branch holds.
- The other half of that work, the contracts, the module SDK, the REST server and client and the OpenAPI files, lives in `packages/tango-module-sdk/` and `packages/tango-universal-connector/` and is described in its own change, for geg-ops#605.

Where the pieces of `RaftWrapper` went:

| Piece | In `RaftWrapper` on `main` | On the branch |
|---|---|---|
| A trial from the accepted state; one accept per interval; the model's clock | `solve()`, `accept()` | `ExternalModelWrapper` (D2) |
| Temporary run directory; output directory set before the start | `_start()`, `set_output_dir()` | `ExternalModelWrapper` (D2) |
| Work per interval | `_trial_solves`, `_solve_seconds` | `ExternalModelWrapper` writes them on the wrapper's state (D5) |
| Enthalpy to temperature and back, with TANGO's fluid properties | body of `solve()` | `ExternalLoopWrapper` (D3) |
| Comparing the model's settings with TANGO's | `_check_site`, `_check_alignment`, `_check_coupling_groups` | `loop_checks.py`, on the settings the module reports (D6) |
| Mass rate at both ends; liquid outlet | `_check_flow`, `_check_liquid` | `loop_checks.py`, within limits the module reports (D6) |
| Reading RAFT's template; writing TANGO's well size into it; starting `RaftModel` | `prepare()`, `_start()` | RAFT's module, now the URSON module in URSON's repository |
| RAFT's own checks: condition modes, steps at `timestep_min`, supported fluids | `_check_flow`, `_check_dt_min_proceeds` | RAFT's module |
| RAFT's `TimestepError` as `ConvergenceError` | body of `solve()` | RAFT's module raises the contract's convergence error (D6) |
| Step statistics and the profile along the well | `solve_stats`, `well_profiles()` | Reported by the module as diagnostics, recorded by `ExternalLoopWrapper` (D5) |

## Goals / Non-Goals

**Goals:**

- One lifecycle that every wrapper shares, so the orchestrators and the results export need no code per model.
- One wrapper per contract in tango-core, so a second module of a contract needs no code in tango-core.
- The same module reached in tango-core's process or over REST through the same port, so the two can be compared on the same run.
- A module chosen by name in the scenario and installed as a package, so swapping a module is a config change.

**Non-Goals:**

- See `proposal.md`.

## Decisions

Built on the branch and still to be reviewed with the TANGO Lead. Where a decision answers one of the open questions of the first version, it says so.

### D1: Five levels, each with one job

- **Component** (a registered type and variant, `ExternalLoopSubsurface`): the place in the circuit. It chooses the boundary conditions (the loop's outlet pressure is `target_extraction_pressure`), turns the wrapper's result into its outlet `Stream` and its own state, and hands the wrapper's lifecycle to the orchestrator.
- **Wrapper** (`ExternalLoopWrapper`, a subclass of `ExternalModelWrapper`): TANGO's side of one contract. It converts between TANGO's terms and the contract's messages, checks those values, and records them as `LockedState`. The base class gives it the lifecycle.
- **Port** (`ModelBackend`, and `LoopModelBackend`, which adds `diagnostics`): what the wrapper calls. Four operations: `describe` (the model's settings, when the workflow is built), `start` (on the first trial), `trial`, and `commit`.
- **Adapter**: one way of reaching a module that implements the port. `InProcessLoopBackend` calls a module in tango-core's process; the REST client of `tango-universal-connector` (`HttpBackend`) calls a module's server.
- **Module**: the model behind its contract, in its own package and repository (the URSON module, in URSON's repository, for RAFT). tango-core never imports it by name and ships none.

Why: the core depends on one port and on nothing model- or transport-specific. A new module of a contract adds a package and no code in tango-core. A new transport adds one adapter. Neither changes the wrapper or the orchestrators.

This answers open question 5 of the first version: the process boundary is one more adapter behind the port.

### D2: The lifecycle contract

Every wrapper follows these rules, and `ExternalModelWrapper` enforces 2 to 6:

1. `prepare` runs when the workflow is built, from the component's `init()`. The adapter's `describe` has the module read its template and report its settings; the wrapper compares them with TANGO's and raises `ConfigError` on a mismatch. Nothing is started.
2. `set_output_dir(directory)` is optional and allowed only before the first trial. Without it, the model's files go to a temporary directory that is removed when the process exits.
3. The first trial starts the model, so a config that is only validated never starts it.
4. A trial runs from the accepted time to the accepted time plus the step length, starting from the accepted state. The caller never passes a start time.
5. A trial can be repeated any number of times, and each one replaces the previous. A trial that fails, in the adapter or in the wrapper's check or record of its result, raises an error and leaves no trial pending.
6. `accept()` records what the model reports about the pending trial, commits it, advances the accepted time by its length, and writes the work counters (D5). Without a pending trial it raises `RuntimeError`, a bug in TANGO's own code.
7. The wrapper never decides when a step is accepted; the orchestrator does.

A wrapper writes its own `prepare` and `solve` in TANGO's terms on top of the base class's `_open` and `_trial`, and implements five hooks: `_backend`, `_check_settings`, `_check_result`, `_record_trial` and `_record_accepted_trial`. The first version had three; recording became two hooks so that a trial whose record fails also leaves nothing pending.

### D3: Messages from the contract

The messages between the wrapper and the adapter are the contract's, frozen pydantic models defined in `tango_module_sdk.contract` (the change for geg-ops#605). For a subsurface loop:

| Message | What it carries |
|---|---|
| `LoopSetup` | the module's template (`template`) and the loop's geometry: three segment lengths, diameter, roughness |
| `LoopSettings` | the model's site (fluid, rock, initial temperature and gradient), its segment lengths and the condition each wellhead fixes, its mass tolerance (`mass_rate_rel_tol`), whether it represents liquid only (`liquid_only`), and optionally the key in its own config behind each setting (`setting_sources`) |
| `LoopTrialInputs` | `injection_wellhead`: mass rate and temperature; `production_wellhead`: pressure |
| `LoopTrialResult` | pressure, temperature and mass rate at each wellhead |
| `LoopTrialDiagnostics` | optionally, the profile along the well; the model's own statistics, by its names, each with a unit |

They carry temperature in SI units and refuse non-finite values when they are built. `ExternalLoopWrapper` converts the inlet's enthalpy to temperature, and the outlet's temperature back to enthalpy, with TANGO's own fluid properties (`FluidState`, `common.fluid_name` and `common.coolprop_backend`). The inlet temperature is converted at the inlet stream's pressure, the injection pressure of the previous pass, which `SystemBCIteration` iterates until it stops changing.

An adapter that receives anything other than the message its contract prescribes raises `ModuleContractError`.

### D4: Trial modes

`TrialMode` comes from the contract (`tango_module_sdk.contract.envelope`):

| Mode | Meaning | Served on the branch by | Component's `keeps_external_state` |
|---|---|---|---|
| `repeatable` | Each trial restarts from the accepted state; a commit makes it final | `ExternalLoopWrapper` (RAFT, the stand-in loop) | `True` |
| `stateless` | No state between calls; nothing is committed | `InProcessSurfacePlantBackend` (RevORC); no wrapper or component yet | `False` |

`ExternalLoopWrapper` declares `repeatable`, and `ExternalLoopSubsurface` sets `keeps_external_state`, which `SystemDirect` reads.

A model whose trials cannot be repeated (every call advances it) has no mode: the contract leaves it out until such a model is coupled, and its mode is designed with that model (open question 3). `SystemBCIteration` re-solves every component on every pass, which such a model cannot do.

### D5: State: the base class writes two counters, the wrapper owns the rest

In `accept()`, the base class writes `trial_solves` and `solve_seconds` on the wrapper's state, which it requires through the `WorkCounters` protocol. `ExternalLoopState` and `ExternalLoopHistory` hold the rest:

- the pressure, temperature and mass rate at both wellheads, written on every trial;
- the model's own statistics of the accepted trial, under the model's names and units. `ModelStatisticsHistory` keeps one column per name, NaN where a timestep lacks it. A statistic named like one of TANGO's own records is refused with `ConfigError`, since its summary column would take that record's place;
- the profile along the well of the accepted trial (`s_nodes`, `P_nodes`, `T_nodes`, and `h_nodes` from TANGO's fluid properties), empty when the model reports none. The profile is recorded and never checked: it is the model's interior.

On `main`, RAFT's state also held its values per element and its list of internal timestep sizes. A module reports only what its contract carries, so those are no longer recorded.

### D6: Errors and checks

Errors from a module follow the contract's error kinds, the same in process and over REST:

| What happened | In process (`in_process.py`) | Over REST (connector) |
|---|---|---|
| The module reports a configuration, convergence or physics failure | `ConfigError`, `ConvergenceError`, `ComponentSolveError` (`MODEL_ERROR_TYPES`), with the module's message | the same errors and messages |
| The module answers outside its contract | `ModuleContractError` | `ExternalProtocolError` |
| Any other failure in the module | propagates with its traceback | `ExternalExecutionError` |

`ModuleContractError` is a `RuntimeError`, not a `TangoError`, so no optimizer counts a broken module as an infeasible design.

TANGO's checks of what crosses belong to the loop, so they live in `loop_checks.py` and apply to every loop module:

- The model's settings against TANGO's config: the site, the segment lengths, and the condition each wellhead fixes. A mismatch raises `ConfigError`, naming each setting by the key in the module's own config when the module reports it (RAFT: `material.solid.density`).
- In every trial, the mass rate at both wellheads against the loop's, within the module's own tolerance (`mass_rate_rel_tol`; RAFT reports 1e-3). A mismatch raises `ConfigError`.
- For a module that represents liquid only (`liquid_only`), a production outlet that is not compressed liquid raises `SaturationError`, which the optimizer counts as an infeasible design.

The module runs the checks that need its own reports (RAFT: the condition each end held, steps accepted at `timestep_min`) and raises its contract's errors.

### D7: One wrapper per contract

`ExternalLoopWrapper` serves every subsurface-loop module. It names no model: the component connects it to a module (`connect`) with the module's registered name and the adapter that reaches it. The name appears in error messages and in TANGO's outputs.

This answers open question 3 of the first version (one wrapper per physics contract or per model) with one per contract. What is specific to RAFT, its template, its own checks and its diagnostics, lives in RAFT's module.

### D8: Finding a module

A module's package registers a typed entry (`SubsurfaceLoopModule` or `SurfacePlantModule`) under the entry-point group `tango.modules`. `load_module(name, entry_type)` returns the entry registered as `name`, and raises `ConfigError` when no package registers that name, when two do, when the entry point names nothing that loads or no module entry, and when the module speaks another contract than the component expects. The contract is compared through the entry's typed class, never as a string.

Why: entry points are Python's standard plugin mechanism. Installing the package is all it takes for tango-core to find the module, and tango-core's repository names no module.

### D9: How a module runs

The scenario names only the module and its template:

```yaml
grouped_subsurface:
  type: grouped_subsurface
  variant: external
  module: my_loop
  template: my_loop.yaml
```

How the module runs is chosen per run, in the modules file passed as `--modules`. Per module name, `run` is one of:

- `in_process`: tango-core builds the module in its own process on `template_dir`, through the contract's in-process adapter.
- `start_server`: tango-core starts the module's server with `command` on `port`, on this machine only, waits until its info route answers, shares it between the components that use the module, and stops it when the run ends, however the run ends. In `command`, `{template_dir}` and `{port}` are replaced and nothing else is expanded. The server's output goes to a log file, and a server that stops before it answers is reported with the end of its log.
- `running_server`: tango-core uses the server at `url`, which reads templates from the folder it was started on, and leaves it running.

A scenario with an external module and no modules file is a `ConfigError` naming `--modules`, and so is a module the file does not name. Over REST, a model's own output files stay on its server; the results export says so and saves none.

Why: whether a module runs in process or on a server is a property of the machine and the run. Keeping it out of the scenario lets the same scenario run both ways and their results be compared.

### D10: Module log levels

`tango_core run --module-log-level my_loop=DEBUG` sets how much a module logs, apart from `--log-level`. In process, the adapter sets the module's package logger for each call and restores it after; a module tango-core was not asked about logs at `WARNING`. Over REST the level goes with the session the client opens, and the module's server applies it to that session's calls.

### D11: What a component does with its wrapper

`ExternalLoopSubsurface` does five things with its wrapper (`loop_model`):

1. in `init()`, finds how the module runs, connects the wrapper to it, and calls `prepare` with the template and the loop's geometry;
2. calls the wrapper's `solve()` in its own solve, and turns the result into its outlet and state;
3. calls the wrapper's `accept()` in `accept_timestep()`;
4. includes the wrapper's `state` in `snapshot_convergence_state()` and `restore_convergence_state()`;
5. adds the wrapper's `(state, history)` pair in `_state_history_pairs()`, and sets `keeps_external_state`.

The results export and the phase diagrams find every `ExternalLoopSubsurface`. Output folders and columns are named after the module (`output_name`): `<stem>.<output_name>/` and `<component>.<module>_<value>`, and the model's records sit under `loop_model:` in `results.yml`.

### D12: Tests

- **Backend conformance** (`tests/unit/test_model_backend_conformance.py`), run against a stand-in loop model whose rock keeps its state across steps (`tests/stand_in_loop.py`) and against a stand-in loop module that reports a well profile and statistics (`tests/profiled_loop.py`), reached in process: `describe` starts nothing; the model holds the conditions it is given; the same inputs give the same result whatever trials came before; a commit keeps the last trial; a failed trial leaves the committed state unchanged.
- **Wrapper lifecycle** (`tests/unit/test_model_wrapper_lifecycle.py`), against `ExternalLoopWrapper` on that stand-in loop module and against a stand-in wrapper (`tests/stand_in_wrapper.py`): the model starts on the first trial; repeated trials do not advance time; `accept()` without a trial raises; `accept()` advances time by the last trial's length and resets the counters; a failed trial leaves nothing to accept; the output directory cannot change after the first trial.
- **Loop wrapper** (`tests/unit/test_external_loop_wrapper.py`, `test_external_loop.py`, `test_loop_diagnostics.py`, `test_model_statistics_history.py`, `test_loop_checks.py`): the checks of D6 and the records of D5, on the stand-in modules.
- **Modules** (`test_in_process_modules.py`, `test_loop_connection.py`, `test_module_servers.py`, `test_module_log_levels.py`): D8 to D10. The stand-in modules are registered by a test fixture (`tests/conftest.py`), so no module package is installed.
- **The URSON module**: its own tests, the RAFT example and the run on the real URSON are in URSON's repository.

The REST side of the same port is tested with the connector, in the change for geg-ops#605.

## How a module plugs in

A second module of an existing contract needs no change in tango-core:

1. Agree the coupling and the readiness items with the model's authors (`add-external-model-integration`).
2. Write the module with `tango-module-sdk`: implement its contract's interface, keep its templates in its own template folder, and register it under `tango.modules`.
3. Run the SDK's conformance helper for its contract from the module's own tests.
4. Install the package, add the module to the modules file, and name it with a template in the scenario.

A new contract needs its messages in the SDK, a wrapper subclass of `ExternalModelWrapper` with its five hooks, a component with the five duties of D11, and an in-process adapter.

## Risks / Trade-offs

- **One module per contract.** The loop wrapper and its contract were drawn from RAFT and checked against a stand-in. GOLEM or MOOSE may show what they miss. The surface-plant contract has RevORC, and no component yet.
- **tango-core depends on an unpublished package.** `tango-module-sdk` is a workspace member and is not on PyPI, so tango-core cannot be released to PyPI until it is published.
- **The config changes.** `variant: raft` and the `raft:` block go, and with them the RAFT example; a config with an external module needs `--modules`. Every config and guide that uses RAFT changes with this change.
- **Results change shape.** The model's records move under `loop_model:`, and RAFT's values per element and internal timestep sizes are dropped. Before main's costs (#157) were merged in, three years of the RAFT example on RAFT v0.2.1 gave 2,589 equal values on `main` and on the branch, and the same over REST. After the merge every value matches but the loop's friction, which the loop now works out at its one mass rate rather than RAFT's per-element rates (at most 1.2e-5 relative), and the plant CAPEX that follows from it (3e-8 relative); see `tasks.md` 5.5.
- **The loop's friction needs the model's well profile.** Each component's costs (#157) size the startup pump from the loop's friction, which tango works out from the profile the model reports. A model that reports none leaves it unknown, and sizing the startup pump on it is a `ConfigError`.
- **RAFT is renamed URSON.** Issue #162 names RAFT as URSON, and the module now lives in URSON's repository under that name; the RAFT names here describe `main` and the history of this change.
- **A module in tango-core's process can stop it.** A crash or a hang in the module stops tango-core. Running the module on a server avoids it.

## Open Questions

1. Settled: the rule in `docs/architecture/index.md` keeps a service built on TANGO (a web or browser front end, an API that serves TANGO) out of this repository. It does not cover the REST contract through which a module plugs into TANGO, where the module serves and TANGO is the client. The SDK's server and the REST client are separate packages; tango-core itself installs no HTTP library, and only asks a server it started whether it answers. The rule's text is clarified to say so.
2. Does "`results.yml` must not change" (#162) mean the same values, with the records under `loop_model:` and RAFT's values per element and internal timestep sizes dropped?
3. Models whose trials cannot be repeated (MOOSE, for one): the contract has no mode for them until the first one is coupled. Reject them when `injection_mode` is set (D4), or design lagged coupling?
4. Where does the `out_of_range` policy of `add-external-model-integration` go, now that a surface-plant module reports its validity ranges in its settings?
5. Does TANGO's surface component for RevORC (#158) use the in-process adapter and the REST client of this change?
6. Names: `ExternalModelWrapper`, `ModelBackend`, `ExternalLoopWrapper`, `ExternalLoopSubsurface`, variant `external`, entry-point group `tango.modules`?
