# Proposal

## Why

`RaftWrapper` (`src/tango_core/external/raft_wrapper.py`) is TANGO's only coupling to an external time-marching model, and its interface is written for RAFT alone. The next couplings, RevORC (`add-revorc-coupling`, #158) and possibly MOOSE through its `WebServerControl`, need the same machinery: a trial from the accepted state, an accept once the interval has converged, the model's clock, a lazy start, output files, and the work done per interval. Without a shared base class each wrapper repeats it, and each is held to the coupling rules only by review.

Issue #162 asks for that base class, generalized from `RaftWrapper`, proposed first and agreed before code is written. This change is that proposal.

## What Changes

- Add a base class for external-model wrappers in `src/tango_core/external/`, generic over each model's setup, inputs and results. It fixes the lifecycle (`prepare`, `solve` as a trial from the accepted state, `accept`, the output directory) and leaves the physics to each wrapper.
- Each wrapper declares a trial mode (`repeatable` for RAFT), so the workflow can refuse a coupling the orchestrator cannot run when the config is built.
- Move `RaftWrapper` onto the base class with no change in results. `RaftGroupedSubsurface` passes its inputs as one typed object.
- Find external models' output files and histories in `results_export.py` through the base class instead of through `RaftGroupedSubsurface`.
- One set of lifecycle tests, run against every wrapper, with a minimal stand-in model whose state persists across steps.
- Document how to wrap a new model in `src/tango_core/external/README.md`.

### Non-goals

- A transport or wire protocol (HTTP, a separate process). `design.md` says where one would go; nothing is built.
- Validity bounds and the `out_of_range` policy in the base class.
- A plugin system or entry points, a non-goal of `add-external-model-integration`.
- Any change to RAFT, its template, or what TANGO checks at the interface.
- The RAFT-specific plotting in `phase_diagrams.py`.

## Capabilities

### New Capabilities

- `external-model-wrapper`: the lifecycle every wrapper of an external model follows, and what a component holding one does with it.

### Modified Capabilities

None. `external-model-integration` (#159) is not archived yet; this change follows it and refers to it.

## Impact

- New module in `src/tango_core/external/` for the base class (name in `design.md`, open question 7).
- `src/tango_core/external/raft_wrapper.py`: moved onto the base class; its RAFT-specific code is unchanged.
- `src/tango_core/components/well/grouped_subsurface.py`: one call site.
- `src/tango_core/results_export.py`: finds wrappers through the base class.
- `tests/`: lifecycle tests and a stand-in model. `tests/unit/test_raft_wrapper.py` and `tests/regtest/test_raft_integration.py` stay unchanged.
- `src/tango_core/external/README.md`: how to wrap a new model, next to the coupling steps that `add-external-model-integration` adds there.
- No change in results: `results.yml` from `templates/AGS_ORC_electric_raft.yml` keeps its values, wall time excepted.
