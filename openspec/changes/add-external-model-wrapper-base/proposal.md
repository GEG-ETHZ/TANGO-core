# Proposal

## Why

`RaftWrapper` was TANGO's only coupling to an external time-marching model, and its interface was written for RAFT alone: it imported `geg_raft`, read RAFT's template from `templates/raft/`, and named RAFT in the component, the results export and the phase diagrams. The next couplings need the same machinery: RevORC as a surface plant (#158), and other subsurface models such as GOLEM, or MOOSE through its `WebServerControl`. Models in other languages can only be reached in another process, over REST.

Issue #162 asks for a base class for external-model wrappers, generalized from `RaftWrapper`. The first version of this change proposed one. Its design was then built and tried on the branch `exp/universal-connector-prototype`, where it went further: RAFT left tango-core and became a module, a package that plugs into tango-core through its contract, and the module then moved to URSON's repository (RAFT renamed). Any subsurface-loop module now plugs in the same way, in tango-core's own process or as a server over REST.

This change describes tango-core's side of that work, as built on the branch. The contracts a module speaks, the module SDK, the REST server and client, and the published OpenAPI files are described in a separate change, for geg-ops#605.

## What Changes

- `ExternalModelWrapper` and `ModelBackend` in `src/tango_core/external/model_wrapper.py`. The base class runs the lifecycle every wrapper shares: describe the model when the workflow is built, start it on the first trial, run trials from the accepted state, accept the last one, and keep the model's output files where TANGO asks. `ModelBackend` is the port a wrapper reaches its model through: `describe`, `start`, `trial` and `commit`.
- `ExternalLoopWrapper` in `src/tango_core/external/loop_wrapper.py`: TANGO's side of any subsurface-loop model. It converts between TANGO's enthalpy and the contract's temperature with TANGO's own fluid properties, checks what crosses the interface (`src/tango_core/external/loop_checks.py`), and records the wellhead values, the work per timestep, the model's own statistics under the model's names, and the profile along the well when the model reports one.
- **BREAKING** The `grouped_subsurface` variant `raft` (`RaftGroupedSubsurface` and its `raft:` block) is replaced by the variant `external` (`ExternalLoopSubsurface`). A scenario names the module by the name its package registers (`module:`) and a file in the module's template folder (`template:`).
- tango-core finds an installed module by that name through the `tango.modules` entry-point group (`src/tango_core/external/modules.py`), and refuses a module that speaks another contract than the component it is plugged into.
- In-process adapters (`src/tango_core/external/in_process.py`) reach a module in tango-core's process through the same port as the REST client of `tango-universal-connector`. A module's own errors become the same TANGO errors in process and over REST.
- **BREAKING** The modules file (`src/tango_core/external/modules_file.py`) says how each module runs: in process, on a server TANGO starts for the run, or on a server already running. `tango_core run` and `tango_core validate` take it as `--modules`; a scenario with an external module needs it. Servers TANGO starts are managed by `src/tango_core/external/module_servers.py`.
- `tango_core run --module-log-level MODULE=LEVEL` sets each module's log level apart from tango-core's own, in process and on a module's server (`src/tango_core/external/module_log_levels.py`).
- The results export and the phase diagrams find loop models through `ExternalLoopSubsurface` instead of `RaftGroupedSubsurface`. Output folders and columns are named after the module: `<stem>.<output_name>/` and `<component>.<module>_<value>`. A model without a profile along the well is drawn from its inlet to its outlet.
- **BREAKING** RAFT leaves tango-core: `src/tango_core/external/raft_wrapper.py`, `templates/raft/`, the RAFT example `templates/AGS_ORC_electric_raft.yml` and the optional `raft` dependency group are removed. RAFT, renamed URSON, runs as the URSON module (`urson`), which lives in URSON's repository with its own example. tango-core ships no module, and `tango_core init` copies the templates and applications only.
- `LockedState` holds values that contain pydantic models, which the model's statistics need.
- Tests: backend conformance, wrapper lifecycle, the loop wrapper's checks and records, finding and running modules, and module log levels, run against stand-in loop modules: one whose rock keeps its state across steps, and one that reports a well profile and statistics (`tests/profiled_loop.py`). tango-core's tests need no module installed.

### Non-goals

- The contracts a module speaks (their messages, routes and versions), the module SDK `tango-module-sdk`, the REST server and client, and the OpenAPI files. They are the separate change for geg-ops#605; this change uses them.
- TANGO's surface component for RevORC (#158). The in-process adapter for surface-plant modules is here; no component uses it yet.
- Models whose trials cannot be repeated. The contract has no mode for them until the first one is coupled.
- Validity bounds and the `out_of_range` policy of `add-external-model-integration` (#159).
- The URSON module, and any change to URSON itself: both live in URSON's repository.

## Capabilities

### New Capabilities

- `external-model-wrapper`: the lifecycle every wrapper of an external model follows, the port it reaches its model through, and what TANGO checks and records for a subsurface-loop model.
- `external-modules`: how a scenario names a module, how tango-core finds it, and how it runs, in process or on a server.

### Modified Capabilities

None. `add-external-model-integration` (#159) is not archived; this change refers to it.

## Impact

- New modules in `src/tango_core/external/`: `model_wrapper.py`, `loop_wrapper.py`, `loop_checks.py`, `loop_connection.py`, `in_process.py`, `modules.py`, `modules_file.py`, `module_servers.py`, `module_log_levels.py`. `raft_wrapper.py` is removed.
- `src/tango_core/components/well/grouped_subsurface.py` and `components/registry.py`: `ExternalLoopSubsurface` under `("grouped_subsurface", "external")`.
- `src/tango_core/results_export.py`, `src/tango_core/phase_diagrams.py`, `src/tango_core/cli.py` and `src/tango_core/core/locked_state.py`.
- Config: a config with `variant: raft` is refused; `templates/AGS_ORC_electric_raft.yml` is removed. A config with an external module runs with `--modules <file>`.
- Dependencies: tango-core depends on `tango-module-sdk`, a uv workspace member that is not published on PyPI. The REST client, `tango-universal-connector`, is imported only when a module runs on a server.
- Results: the records of the loop model move under `loop_model:` in `results.yml`, keeping their names. RAFT's values per element and its list of internal timestep sizes are no longer recorded.
- `docs/architecture/index.md` keeps a service that serves TANGO, and any front end, out of this repository. Its text is clarified so that it does not cover the REST contract through which modules plug into TANGO, where the module serves and TANGO is the client (`design.md`, open question 1). tango-core's own code holds no HTTP server or client; it starts a module's server process and asks its info route whether it answers.
