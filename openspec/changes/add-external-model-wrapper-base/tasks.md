# Tasks

Ticked items are done on the branch `exp/universal-connector-prototype`.

## 1. Agreement

- [ ] 1.1 Review this change with the TANGO Lead and settle the open questions in `design.md` (the architecture rule is settled).

## 2. Tests first

- [x] 2.1 Add a stand-in loop model whose rock keeps its state across steps, and a stand-in wrapper on it, in `tests/`.
- [x] 2.2 Write the backend conformance tests (`design.md` D12), run against the stand-in and a stand-in loop module (`tests/profiled_loop.py`).
- [x] 2.3 Write the wrapper lifecycle tests (D12), run against `ExternalLoopWrapper` on a stand-in loop module and the stand-in wrapper.
- [x] 2.4 Add a test that the results export saves none of a model's own files when the model runs on a server (`packages/tango-universal-connector/tests/test_http_loop_module.py`).

## 3. Wrapper and port

- [x] 3.1 Add `ExternalModelWrapper`, `ModelBackend` and the work counters in `src/tango_core/external/model_wrapper.py`.
- [x] 3.2 Add `ExternalLoopWrapper`, its state and history, and the model's statistics in `src/tango_core/external/loop_wrapper.py`, with TANGO's loop checks in `loop_checks.py`.
- [x] 3.3 Let `LockedState` hold values that contain pydantic models.
- [x] 3.4 Replace `RaftGroupedSubsurface` with `ExternalLoopSubsurface`, variant `external`.
- [x] 3.5 Have the results export and the phase diagrams find loop models through `ExternalLoopSubsurface`, and draw a loop without a profile along the well from its inlet to its outlet.

## 4. Modules

- [x] 4.1 Find modules through the `tango.modules` entry-point group (`modules.py`).
- [x] 4.2 Add the in-process adapters for both contracts, with the error mapping shared with the REST client (`in_process.py`).
- [x] 4.3 Add the modules file, the three ways to run, and the servers TANGO starts (`modules_file.py`, `module_servers.py`, `loop_connection.py`), with `--modules` on `run` and `validate`.
- [x] 4.4 Add `--module-log-level` (`module_log_levels.py`).
- [x] 4.5 Move RAFT into its module, with its template and mesh; remove `raft_wrapper.py` and `templates/raft/`.
- [x] 4.6 Move the RAFT module and the RAFT example out of tango-core, to URSON's repository; run tango-core's tests on stand-in modules, and have `tango_core init` copy no module files.

## 5. Verification

- [x] 5.1 Merge `main` into the branch: `ExternalLoopSubsurface` takes the cost methods `GroupedSubsurfaceComponent` gained in #157, and the RAFT names follow the URSON rename if it has landed.
- [x] 5.2 `just check` passes after the merge.
- [ ] 5.3 The URSON module's integration test on the real URSON passes, in URSON's repository.
- [x] 5.4 Before the merge, while the RAFT example was in tango-core: run `templates/AGS_ORC_electric_raft.yml` for three years on `main` @ `5eada858` and on the branch, in process and over REST, with RAFT v0.2.1. Every value both runs record is equal, except `solve_seconds`: 2,589 values, none different.
- [x] 5.5 Repeat 5.4 after the merge, against `main` @ `9602000b`, in process: of 124 values every one matches but `solve_seconds`, the loop's friction (at most 1.2e-5 relative) and the plant CAPEX (3e-8). The friction is worked out at the loop's one mass rate, not RAFT's per-element rates, which stray from it within RAFT's solver tolerance; on the same profile both give the two values exactly.

## 6. Documentation

- [x] 6.1 Update `docs/components/grouped-subsurface.md`, the generated config and output references, and the install guide for the external variant.
- [x] 6.2 Clarify in `docs/architecture/index.md` that the rule on services does not cover the modules' REST contract (open question 1).
- [ ] 6.3 Add to the docs site how a module plugs in (`design.md`, "How a module plugs in"), linking the module SDK's README.
- [ ] 6.4 Run `just docs-build`.

## 7. Archive

- [ ] 7.1 After review, archive the change, so its specs move to `openspec/specs/external-model-wrapper/spec.md` and `openspec/specs/external-modules/spec.md`.
