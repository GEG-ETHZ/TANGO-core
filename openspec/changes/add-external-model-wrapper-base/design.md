# Design

## Context

- `RaftWrapper` (`src/tango_core/external/raft_wrapper.py`) drives RAFT. `RaftGroupedSubsurface` (`src/tango_core/components/well/grouped_subsurface.py`) calls `raft.solve(inlet, step.dt, P_outlet)` on every pass of `SystemBCIteration`, and `raft.accept()` once per sync interval, from `accept_timestep()`, after the interval has converged.
- `add-revorc-coupling` (#158) couples RevORC as a surface plant: a stateless model, evaluated in batches of about 288 operating points per step, behind a backend protocol (`RevOrcBackend`: a surrogate first, the detailed model later; both Python).
- `add-external-model-integration` (#159) sets the TANGO side of every coupling: one component and one wrapper module per model, a backend protocol in each wrapper, a pinned dependency group, interface checks with an `out_of_range` policy, and a test that reproduces the package's own outputs.
- `docs/runtime/external-coupling.md` (#164) describes the RAFT coupling as seven points another model must meet.
- MOOSE's `WebServerControl` only steps forward (#162).
- Tests that exist: `tests/fake_raft_model.py`, a stand-in that enforces RAFT's coupling contract; `tests/unit/test_raft_wrapper.py`; `tests/regtest/test_raft_integration.py`; and the CI job on the real package.

What in `RaftWrapper` is generic, and where it goes:

| Piece | In `RaftWrapper` today | Proposed home |
|---|---|---|
| A trial from the accepted state; one accept per interval | `solve()`, `accept()` | Base class (D2) |
| Accepted time, pending trial, error on an accept without a trial | `_accepted_time_seconds`, `_trial_end_seconds` | Base class (D2) |
| Model started on the first trial; temporary run directory removed at exit; output directory set before start | `_start()`, `set_output_dir()`, `_run_dir`, `_output_dir` | Base class runs the steps; the wrapper writes its model's config (D7) |
| Work per interval | `_trial_solves`, `_solve_seconds`, written to `state` on accept | Base class (D5) |
| The shared `Common`, for conversions | `_common`, set in `prepare()` | Base class |
| Checks of the model's config against TANGO's | `_check_site`, `_check_alignment`, `_check_coupling_groups` | RAFT wrapper |
| Setup and result types | `LoopGeometry`, `RaftLoopResult` | RAFT wrapper (D3) |
| Boundary conditions keyed by RAFT's group labels; enthalpy to temperature and back | body of `solve()` | RAFT wrapper |
| Interface checks | `_check_flow`, `_check_liquid`, `_check_dt_min_proceeds` | RAFT wrapper (D6) |
| RAFT's `TimestepError` as `ConvergenceError` | body of `solve()` | RAFT wrapper (D6) |
| Step statistics and the profile along the well | `solve_stats`, `well_profiles()`, `_record_well_profile()` | RAFT wrapper |

## Goals / Non-Goals

**Goals:**

- One lifecycle that every wrapper shares, so the orchestrators and the results export need no code per model.
- `RaftWrapper` moved onto it with the same results.
- A second model's wrapper written against the base class and a short checklist, without copying `RaftWrapper`.

**Non-Goals:**

- See `proposal.md`.

## Decisions

### D1: Three levels, each with one job

- **Component** (a registered type and variant): the place in the circuit. It chooses the boundary conditions (RAFT's loop fixes the outlet pressure at `target_extraction_pressure`), turns the wrapper's result into its outlet `Stream` and its own state, and hands the wrapper's lifecycle to the orchestrator.
- **Wrapper** (one module per model, a subclass of the base class): the physics contract of one model. Typed setup, inputs and results in TANGO's terms; every conversion to and from the model's own terms; the interface checks; the model's values recorded as `LockedState`. The base class gives it the lifecycle.
- **Backend** (`add-external-model-integration`): one implementation of the model the wrapper drives: the package in process, a surrogate, a detailed model. A model that has to run in another process (that spec's fallback, or an HTTP connector later) is one more backend of the same wrapper; the wrapper's conversions and checks stay as they are.

Why: #162 puts the base class one level above the backend protocol. Keeping any process boundary at the backend level keeps the rule of one wrapper per model, and the physics of a coupling stays in TANGO, where it is reviewed and where `.agent/rules/external-coupling.md` places it.

Alternative considered: a generic `HttpWrapper` beside `RaftWrapper`. It needs no per-model code in TANGO, but every model reached that way would have its conversions and interface checks in its server, outside TANGO. A generic HTTP backend, reusable by any wrapper, keeps the per-model wrapper and still needs no per-model transport code. Where such a backend's code lives is not part of this change.

### D2: The lifecycle contract

Every wrapper follows these rules, and the base class enforces 2 to 6:

1. `prepare(common, setup)` runs when the workflow is built, from the component's `init()`. It reads the model's own configuration, compares it with TANGO's, and raises `ConfigError` on a mismatch. It writes only the values TANGO owns (RAFT: the well diameter and roughness) and starts nothing.
2. `set_output_dir(directory)` is optional and allowed only before the first trial. Without it, the model's files go to a temporary directory that is removed when the process exits.
3. The first `solve()` starts the model, so a config that is only validated never starts it.
4. `solve(inputs, dt_seconds)` is a trial from the accepted time to the accepted time plus `dt_seconds`, starting from the accepted state. The caller never passes a start time: the wrapper keeps the model's clock.
5. A trial can be repeated any number of times, and each one replaces the previous. A trial that fails, in the model or in TANGO's checks after it, raises a `TangoError` and leaves no trial pending.
6. `accept()` commits the last successful trial, advances the accepted time by its length, and writes the work counters (D5). Without a pending trial it raises `RuntimeError`, a bug in TANGO's own code.
7. The wrapper never decides when a step is accepted; the orchestrator does.

Rule 5 differs from `RaftWrapper` today in one detail: after a failed RAFT solve the wrapper keeps the previous trial's end time, and after a failed interface check RAFT keeps the rejected trial pending. Nothing calls `accept()` after a failed trial today, so results are unaffected; the base class makes it a rule.

Why: these are the rules RAFT's coupling already relies on (#164), stated once so a second model is held to them by code and tests.

### D3: Typed setup, inputs and results per model

The base class is generic over three types that each wrapper defines:

| Type | What it holds | RAFT |
|---|---|---|
| Setup | What `prepare()` receives besides `Common` | `LoopGeometry`, as today |
| Inputs | What one trial receives, in TANGO's terms | `RaftLoopInputs`: the inlet `Stream` and the outlet pressure, today two arguments of `solve()` |
| Result | What one trial returns, in TANGO's terms | `RaftLoopResult`, as today |

The base class fixes only the lifecycle and never reads inside these types. The mapping to the model's own names, units and sign conventions (RAFT: the groups `well_1_inlet` and `well_1_outlet` of its template, mass rate positive into the model) stays in the wrapper. For RAFT, one call site changes: `self.raft.solve(RaftLoopInputs(inlet, P_outlet), step.dt)` in `RaftGroupedSubsurface`.

Why: it is #162's suggestion. The orchestrator needs only the lifecycle, and each model's physics stays typed and checked where it is defined. Whether these types are dataclasses or pydantic models is open question 3.

### D4: How a model's trials relate to its state

Each wrapper class declares a trial mode, a `StrEnum`:

| Mode | Meaning | Example | Component's `keeps_external_state` |
|---|---|---|---|
| `repeatable` | Each trial restarts from the accepted state; `accept()` commits it | RAFT | `True` |
| `stateless` | No state between calls; any call can be repeated; `accept()` commits nothing | RevORC's surrogate and detailed model (#158) | `False` |

A third mode, `forward_only`, is a model that advances on every call and cannot repeat a trial, as MOOSE's `WebServerControl` does. It is specified here and added with the first model that needs it. The workflow then rejects such a model with a `ConfigError` in a config with `injection_mode` set, because `SystemBCIteration` re-solves every component on every pass. It allows it without `injection_mode`, where `SystemDirect` solves each component once per interval. Coupling it inside the convergence loop (lagged coupling) needs a separate numerical design.

`stateless` is added in this change only if RevORC's wrapper moves onto the base class now (open question 1).

Why: #162 asks how a model that cannot retry is handled. A declared mode lets the workflow refuse an unsupported combination when it is built, before a run gives a wrong answer. Adding a mode before a model uses it would be code no configuration selects (`add-external-model-integration`, D5).

### D5: State: the base class writes two counters, the wrapper owns the rest

In `accept()`, the base class writes two fields on the wrapper's state: `trial_solves` (trials since the last accept) and `solve_seconds` (their wall time), both `LockedState[float]`. It requires them through a protocol and does not own the state class. Each wrapper keeps its own `*State` and `*History` pair, so `RaftWrapperState` and `RaftWrapperHistory` keep their fields and their order, and `results.yml` and `.smry.csv` keep their layout. Every other field is the model's: boundary values on each trial, diagnostics and profiles on accept.

Alternative considered: a base state class that each wrapper's state inherits. Rejected: dataclass inheritance puts the base fields first, which reorders RAFT's state in `results.yml` and gains nothing.

### D6: Errors and checks stay with the wrapper

The base class translates no errors. Each wrapper maps the failures its model documents to TANGO errors that carry the time window and the inputs (RAFT: `TimestepError` to `ConvergenceError`), and runs its own interface checks. Any other exception propagates unchanged, as `Workflow` does with errors raised in `init()`.

The `out_of_range` policy of `add-external-model-integration` stays in the wrappers that have validity bounds (RevORC; RAFT has none) and moves into the base class when a second wrapper needs the same code.

Why: a catch-all in the base class would report a bug in TANGO as a failure of the model. Error categories for a process boundary (timeouts, protocol errors) belong to that backend, later.

### D7: Output files

On the first trial, the base class creates the temporary run directory, registers its removal at exit, and calls the wrapper's hook to start the model there; `set_output_dir()` and its guard move to the base class. The wrapper writes its model's config into the run directory (RAFT: the template with TANGO's well size, the mesh path and the output settings) and starts the model.

`results_export.keep_external_outputs` and `_named_histories` find every component that holds a wrapper, instead of checking for `RaftGroupedSubsurface`. Directories and CSV columns are named after the wrapper's field, so RAFT's stay `<stem>.raft/` and `<name>.raft_<field>`.

### D8: What a component does with its wrapper

A component that holds a wrapper does five things, all in `RaftGroupedSubsurface` today:

1. calls `wrapper.prepare()` in `init()`;
2. calls `wrapper.solve()` in its own `solve()`, and turns the result into its outlet and state;
3. calls `wrapper.accept()` in `accept_timestep()`;
4. includes `wrapper.state` in `snapshot_convergence_state()` and `restore_convergence_state()`;
5. adds the wrapper's `(state, history)` pair in `_state_history_pairs()`, and sets `keeps_external_state` from the wrapper's trial mode (D4).

These go into `src/tango_core/external/README.md`. They do not become a mixin yet: there is one such component. If RevORC's surface repeats the same code, it moves into a mixin then.

### D9: Tests

One set of lifecycle tests, run against every wrapper with pytest parameters: `RaftWrapper` on `FakeRaftModel`, and a minimal stand-in wrapper in `tests/` whose model has real state across steps (a loop that cools a lumped rock volume), so that repeating and committing can be tested. The tests:

- the same inputs give the same result, whatever trials came before;
- repeated trials do not advance time;
- `accept()` without a pending trial raises;
- `accept()` advances time by the last trial's length, and resets the counters;
- a failed trial, in the model or in a check, leaves no trial pending and the accepted state unchanged;
- no model is started before the first trial;
- `set_output_dir()` after the first trial raises.

The tests are written first. Against today's `RaftWrapper` they pass, except the failed-trial case, which fails until the base class enforces D2 rule 5.

## Interface sketch

Illustrative; the signatures are settled in review.

```python
class TrialMode(StrEnum):
    """How a model's trials relate to its accepted state."""

    REPEATABLE = "repeatable"
    """Each trial restarts from the accepted state; accept() commits it."""


class WorkCounters(Protocol):
    """The fields the base class writes on a wrapper's state in accept()."""

    trial_solves: LockedState[float]
    solve_seconds: LockedState[float]


class ExternalModelWrapper(BaseModel, StateMethods, ABC, Generic[SetupT, InputsT, ResultT]):
    """The lifecycle every external-model wrapper shares (D2)."""

    trial_mode: ClassVar[TrialMode]

    def prepare(self, common: Common, setup: SetupT) -> None: ...
    def set_output_dir(self, directory: Path) -> None: ...
    def solve(self, inputs: InputsT, dt_seconds: float) -> ResultT: ...
    def accept(self) -> None: ...

    # Written by each model's wrapper
    @abstractmethod
    def _check_setup(self, common: Common, setup: SetupT) -> None: ...
    @abstractmethod
    def _start_model(self, run_dir: Path, output_dir: Path | None) -> None: ...
    @abstractmethod
    def _run_trial(self, t_start: float, t_end: float, inputs: InputsT) -> ResultT: ...
    @abstractmethod
    def _commit_trial(self) -> None: ...
```

## How a second model plugs in

1. Agree the partner change and the readiness items with the model's authors (`add-external-model-integration`).
2. Define its setup, inputs and result types in TANGO's terms (D3), and its trial mode (D4).
3. Write `src/tango_core/external/<model>_wrapper.py`: the four hooks, the conversions, the interface checks, its `*State` and `*History` with the two counters (D5), and its backend protocol.
4. Write or extend the component, with the five duties of D8.
5. Add the wrapper to the lifecycle tests (D9), and add the reproduction test that `add-external-model-integration` requires.

## Risks / Trade-offs

- **One example.** A base class drawn from RAFT alone may fit the next model badly. RevORC's design (#158) is the check: D3 and D4 are written so that its wrapper fits.
- **`solve_seconds` changes meaning slightly.** The base class times the whole trial hook, which includes TANGO's conversions and checks; today only RAFT's own call is timed. Its docstring changes with it.
- **The results export changes.** D7 touches how output directories and CSV columns are found. The RAFT outputs in `tasks.md` are the guard.

## Open Questions

1. Does RevORC's wrapper (#158) move onto the base class in this change, before MS4.2, or after it? This decides whether `stateless` lands now.
2. Does "`results.yml` must not change" (#162) mean the same values, with wall time excluded?
3. Setup, inputs and results as frozen dataclasses, as `RaftLoopResult` is today, or as frozen pydantic models, which check their values when built and give a JSON Schema if a backend ever crosses a process boundary?
4. Forward-only models: rejected when `injection_mode` is set, allowed without it (D4). Agreed, or should lagged coupling be designed now?
5. A process boundary as one more backend of a model's wrapper (D1). Agreed as the direction, with no code in this change?
6. Should the `out_of_range` policy go into the base class now, or after RevORC shows the shared code (D6)?
7. Names: `ExternalModelWrapper` in `src/tango_core/external/model_wrapper.py`?
