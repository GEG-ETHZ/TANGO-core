# Tasks

## 1. Agreement

- [ ] 1.1 Review this change with Chad and settle the open questions in `design.md`.

## 2. Tests first

- [ ] 2.1 Add a stand-in backend whose model has state across steps, and a minimal wrapper on it, in `tests/`.
- [ ] 2.2 Write the backend conformance tests of `design.md` D9, run against the stand-in backend.
- [ ] 2.3 Write the wrapper lifecycle tests of D9, run against `RaftWrapper` on `FakeRaftModel` and against the stand-in wrapper. All pass against today's `RaftWrapper` except the failed-trial case.

## 3. Base class, backend interface and messages

- [ ] 3.1 Add the base class, the trial mode and `ModelBackend` in `src/tango_core/external/`.
- [ ] 3.2 Add the subsurface loop's four messages as frozen pydantic models, with their tests (D9).
- [ ] 3.3 Add the RAFT backend to `raft_wrapper.py`, and run the conformance tests against it on `FakeRaftModel`.
- [ ] 3.4 Move `RaftWrapper` onto the base class and the RAFT backend, keeping its public signatures.
- [ ] 3.5 Have `results_export.py` find wrappers through the base class.

## 4. Verification

- [ ] 4.1 `just check` passes, with `tests/unit/test_raft_wrapper.py` unchanged.
- [ ] 4.2 `tests/regtest/test_raft_integration.py` and the CI job on the real RAFT package pass.
- [ ] 4.3 Run `templates/AGS_ORC_electric_raft.yml` on `main` and on this branch; every value in `results.yml` is equal, except `solve_seconds`.

## 5. Documentation

- [ ] 5.1 Add to `src/tango_core/external/README.md` how to wrap a new model (`design.md`, "How a second model plugs in").
- [ ] 5.2 Run `just docs-build`.

## 6. Archive

- [ ] 6.1 After review, archive the change so the spec moves to `openspec/specs/external-model-wrapper/spec.md`.
