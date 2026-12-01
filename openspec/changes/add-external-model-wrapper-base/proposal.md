# Proposal

## Why

`RaftWrapper` (`src/tango_core/external/raft_wrapper.py`) is TANGO's only coupling to an external time-marching model, and its interface is written for RAFT alone. The next couplings, RevORC (`add-revorc-coupling`, #158) and possibly MOOSE through its `WebServerControl`, need the same machinery: a trial from the accepted state, an accept once the interval has converged, the model's clock, a lazy start, output files, and the work done per interval. Without a shared base class each wrapper repeats it, and each is held to the coupling rules only by review.

Models in other languages are expected to be reached over a REST API later. If the lifecycle and the messages a model exchanges are defined once, in code, that API can be generated from them instead of written a second time.

Issue #162 asks for the base class, generalized from `RaftWrapper`, proposed first and agreed before code is written. This change is that proposal.

## What Changes

- Add a base class for external-model wrappers in `src/tango_core/external/`. It runs the lifecycle (`prepare`, a trial from the accepted state, `accept`, the output directory) and leaves the physics to each wrapper.
- Add one generic backend interface, `ModelBackend` (`describe`, `start`, `trial`, `commit`), through which every wrapper reaches its model. A later HTTP backend implements it once for every model.
- Define the messages a model exchanges as frozen pydantic models in the model's terms (temperature, SI units, finite numbers), so their JSON Schema can describe a REST API later.
- Each wrapper declares a trial mode (`repeatable` for RAFT), so the workflow can refuse a coupling the orchestrator cannot run when the config is built.
- Move `RaftWrapper` onto the base class with a RAFT backend and messages for the subsurface loop, with no change in results and no change to `RaftGroupedSubsurface`.
- Find external models' output files and histories in `results_export.py` through the base class instead of through `RaftGroupedSubsurface`.
- Backend conformance tests and wrapper lifecycle tests, run against every implementation, with a minimal stand-in model whose state persists across steps.
- Document how to wrap a new model in `src/tango_core/external/README.md`.

### Non-goals

- The HTTP backend, the REST API and its wire contract. `design.md` says how they follow from this change; nothing is built.
- Validity bounds and the `out_of_range` policy in the base class.
- A plugin system or entry points, a non-goal of `add-external-model-integration`.
- Any change to RAFT, its template, or what TANGO checks at the interface.
- The RAFT-specific plotting in `phase_diagrams.py`.

## Capabilities

### New Capabilities

- `external-model-wrapper`: the lifecycle every wrapper of an external model follows, the backend interface it reaches its model through, the messages it exchanges, and what a component holding a wrapper does with it.

### Modified Capabilities

None. `external-model-integration` (#159) is not archived yet; this change follows it and refers to it.

## Impact

- New module in `src/tango_core/external/` for the base class, the trial mode and `ModelBackend` (names in `design.md`, open question 7).
- `src/tango_core/external/raft_wrapper.py`: a RAFT backend and the loop's messages added; `RaftWrapper` moved onto the base class, with its public signatures unchanged.
- `src/tango_core/results_export.py`: finds wrappers through the base class.
- `tests/`: backend conformance and wrapper lifecycle tests, and a stand-in model. `tests/unit/test_raft_wrapper.py` and `tests/regtest/test_raft_integration.py` stay unchanged.
- `src/tango_core/external/README.md`: how to wrap a new model, next to the coupling steps that `add-external-model-integration` adds there.
- No change in results: `results.yml` from `templates/AGS_ORC_electric_raft.yml` keeps its values, wall time excepted.
