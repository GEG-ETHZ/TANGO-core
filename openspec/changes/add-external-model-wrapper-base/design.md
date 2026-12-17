# Design

## Context

- `RaftWrapper` (`src/tango_core/external/raft_wrapper.py`) drives RAFT. `RaftGroupedSubsurface` (`src/tango_core/components/well/grouped_subsurface.py`) calls `raft.solve(inlet, step.dt, P_outlet)` on every pass of `SystemBCIteration`, and `raft.accept()` once per sync interval, from `accept_timestep()`, after the interval has converged.
- `add-revorc-coupling` (#158) couples RevORC as a surface plant: a stateless model, evaluated in batches of about 288 operating points per step, behind a backend protocol (`RevOrcBackend`: a surrogate first, the detailed model later; both Python).
- `add-external-model-integration` (#159) sets the TANGO side of every coupling: one component and one wrapper module per model, a backend protocol in each wrapper, a pinned dependency group, interface checks with an `out_of_range` policy, and a test that reproduces the package's own outputs.
- `docs/runtime/external-coupling.md` (#164) describes the RAFT coupling as seven points another model must meet.
- MOOSE's `WebServerControl` only steps forward (#162).
- Models in other languages are expected to be reached over a REST API later. Its operations and message schemas should come from the definitions in this change, so that the in-process and the HTTP path share one contract.
- Tests that exist: `tests/fake_raft_model.py`, a stand-in that enforces RAFT's coupling contract; `tests/unit/test_raft_wrapper.py`; `tests/regtest/test_raft_integration.py`; and the CI job on the real package.

What in `RaftWrapper` is generic, and where it goes:

| Piece | In `RaftWrapper` today | Proposed home |
|---|---|---|
| A trial from the accepted state; one accept per interval | `solve()`, `accept()` | Base class (D2) |
| Accepted time, pending trial, error on an accept without a trial | `_accepted_time_seconds`, `_trial_end_seconds` | Base class (D2) |
| Temporary run directory removed at exit; output directory set before start | `_start()`, `set_output_dir()`, `_run_dir`, `_output_dir` | Base class (D7) |
| Work per interval | `_trial_solves`, `_solve_seconds`, written to `state` on accept | Base class (D5) |
| The shared `Common`, for conversions | `_common`, set in `prepare()` | Base class |
| Reading RAFT's template; writing TANGO's well size, mesh path and output settings into it; starting `RaftModel` | `prepare()`, `_start()`, `_well_end_groups` | RAFT backend (D1) |
| Comparing RAFT's settings with TANGO's | `_check_site`, `_check_alignment`, `_check_coupling_groups` | RAFT wrapper, on the settings the backend reports (D2) |
| Enthalpy to temperature and back | body of `solve()` | RAFT wrapper (D3) |
| Boundary conditions keyed by RAFT's group labels; RAFT's sign of the mass rate | body of `solve()` | RAFT backend (D3) |
| Checks on the exchanged values: mass rate at both ends, liquid outlet | `_check_flow`, `_check_liquid` | RAFT wrapper (D6) |
| Checks that need RAFT's own reports: condition modes, steps at `timestep_min` | `_check_flow`, `_check_dt_min_proceeds` | RAFT backend (D6) |
| RAFT's `TimestepError` as `ConvergenceError` | body of `solve()` | RAFT backend (D6) |
| Step statistics and the profile along the well | `solve_stats`, `well_profiles()`, `_record_well_profile()` | Read from the RAFT backend, recorded by the RAFT wrapper |

## Goals / Non-Goals

**Goals:**

- One lifecycle that every wrapper shares, so the orchestrators and the results export need no code per model.
- One definition of what crosses to a model (the lifecycle and typed messages), from which a REST API can be generated later instead of written a second time.
- `RaftWrapper` moved onto it with the same results.
- A second model's wrapper written against the base class and a short checklist, without copying `RaftWrapper`.

**Non-Goals:**

- See `proposal.md`.

## Decisions

### D1: Three levels, each with one job

- **Component** (a registered type and variant): the place in the circuit. It chooses the boundary conditions (RAFT's loop fixes the outlet pressure at `target_extraction_pressure`), turns the wrapper's result into its outlet `Stream` and its own state, and hands the wrapper's lifecycle to the orchestrator.
- **Wrapper** (one module per model, a subclass of the base class): the TANGO side of one model. It converts between TANGO's terms (`Stream`, enthalpy) and the messages the model exchanges (D3), checks those values, and records them as `LockedState`. The base class gives it the lifecycle.
- **Backend**: one way of reaching the model. Every backend implements one generic interface, `ModelBackend`, with four operations: `describe` (the model's effective settings, at build time), `start` (on the first trial), `trial`, and `commit`. The RAFT backend reaches RAFT in process and lives in the RAFT wrapper's module, the only module that imports `geg_raft` (#159). Other backends of the same model (a surrogate, a detailed model, as in #159 and #158) implement the same interface.

A later HTTP backend implements `ModelBackend` once for every model, and the REST API is that interface on the wire:

| `ModelBackend` | REST, later |
|---|---|
| `describe` | `POST /v1/sessions`, which returns the model's effective settings |
| `start` | on the session's first trial |
| `trial` | `POST /v1/sessions/{id}/trial` |
| `commit` | `POST /v1/sessions/{id}/commit` |

Releasing a session and resolving a timed-out commit (`DELETE /v1/sessions/{id}`, `GET /v1/sessions/{id}/status`) need a process boundary to exist and are added with that backend.

Why: the core then depends on one interface and on nothing model- or transport-specific. A new model adds a backend and its messages; a new transport adds one backend; neither changes the base class or the orchestrators. Keeping the process boundary at the backend keeps each model's conversions and checks in TANGO, where they are reviewed and where `.agent/rules/external-coupling.md` places them.

Alternative considered: a generic `HttpWrapper` beside `RaftWrapper`. It needs no per-model code in TANGO, but every model reached that way would have its conversions and interface checks in its server, outside TANGO, and the in-process path would keep a second, separate definition of the lifecycle.

### D2: The lifecycle contract

Every wrapper follows these rules, and the base class enforces 2 to 6:

1. `prepare` runs when the workflow is built, from the component's `init()`. The backend's `describe` reads the model's own configuration, writes only the values TANGO owns (RAFT: the well diameter and roughness) and reports the model's effective settings; the wrapper compares them with TANGO's and raises `ConfigError` on a mismatch. Nothing is started.
2. `set_output_dir(directory)` is optional and allowed only before the first trial. Without it, the model's files go to a temporary directory that is removed when the process exits.
3. The first trial starts the model, so a config that is only validated never starts it.
4. A trial runs from the accepted time to the accepted time plus the step length, starting from the accepted state. The caller never passes a start time: the base class keeps the model's clock.
5. A trial can be repeated any number of times, and each one replaces the previous. A trial that fails, in the backend or in the wrapper's checks of its result, raises a `TangoError` and leaves no trial pending.
6. `accept()` commits the last successful trial, advances the accepted time by its length, and writes the work counters (D5). Without a pending trial it raises `RuntimeError`, a bug in TANGO's own code.
7. The wrapper never decides when a step is accepted; the orchestrator does.

The public signatures that components call stay each wrapper's own and in TANGO's terms: `RaftWrapper.solve(inlet, dt_seconds, P_outlet)` and `prepare(common, geometry)` keep their signatures, so `RaftGroupedSubsurface` does not change. Inside them, the wrapper builds a message and hands it to the base class, which runs the lifecycle around the backend.

Rule 5 differs from `RaftWrapper` today in one detail: after a failed RAFT solve the wrapper keeps the previous trial's end time, and after a failed interface check RAFT keeps the rejected trial pending. Nothing calls `accept()` after a failed trial today, so results are unaffected; the base class makes it a rule.

Why: these are the rules RAFT's coupling already relies on (#164), stated once so a second model is held to them by code and tests.

### D3: Typed messages in the model's terms

Two kinds of types meet at the wrapper:

- **TANGO's side**, between the component and the wrapper: each wrapper's own signatures, in TANGO's terms (`Stream`, which carries enthalpy). They stay as they are.
- **The messages**, between the wrapper and the backend: frozen pydantic models in the model's terms. They carry temperature, which the wrapper derives from enthalpy with TANGO's fluid properties, and use SI units and plain numbers. Each model defines four: the setup TANGO sends at build time, the settings the model reports, the inputs of a trial, and its result.

The base class is generic over these four message types and never reads inside them. For RAFT's loop:

| Message | Fields |
|---|---|
| Setup | the three segment lengths, the diameter and the roughness (today's `LoopGeometry`) |
| Settings | fluid, rock density, heat capacity and conductivity, initial temperature and gradient, segment lengths, and the condition type at each end |
| Trial inputs | `injection_wellhead`: mass rate and temperature; `production_wellhead`: pressure |
| Trial result | `injection_wellhead` and `production_wellhead`: pressure, temperature and mass rate each |

The ends are named after the loop's wellheads, fixed in code: a generated schema needs fixed field names. The RAFT backend maps them to the groups in RAFT's template (`well_1_inlet` and `well_1_outlet` in the one TANGO ships), and converts RAFT's sign convention (mass rate positive into the model) to the messages' (positive in the direction of flow). The messages are configured with `allow_inf_nan=False`, so a non-finite value fails when the message is built, before TANGO uses it.

Why: pydantic models give a JSON Schema (`model_json_schema()`) and an OpenAPI description, so a REST API later uses these definitions instead of repeating them. Schemas defined in code follow the TANGO commandments, and validating each message when it is built moves the finiteness check that a coupling needs to where the value enters TANGO.

Alternative considered: frozen dataclasses, as `RaftLoopResult` is today. Rejected: a REST API would then need its schemas written separately, and the two would drift.

### D4: How a model's trials relate to its state

Each wrapper class declares a trial mode, a `StrEnum`:

| Mode | Meaning | Example | Component's `keeps_external_state` |
|---|---|---|---|
| `repeatable` | Each trial restarts from the accepted state; `accept()` commits it | RAFT | `True` |
| `stateless` | No state between calls; any call can be repeated; `accept()` commits nothing | RevORC's surrogate and detailed model (#158) | `False` |

A third mode, `forward_only`, is a model that advances on every call and cannot repeat a trial, as MOOSE's `WebServerControl` does. It is specified here and added with the first model that needs it. The workflow then rejects such a model with a `ConfigError` in a config with `injection_mode` set, because `SystemBCIteration` re-solves every component on every pass. It allows it without `injection_mode`, where `SystemDirect` solves each component once per interval. Coupling it inside the convergence loop (lagged coupling) needs a separate numerical design.

`stateless` is added in this change only if RevORC's wrapper moves onto the base class now (open question 1). Its backends would then implement `ModelBackend` with a trial that evaluates a batch of operating points and a commit that does nothing; `bounds()` stays a RevORC-specific addition to its backends.

Why: #162 asks how a model that cannot retry is handled. A declared mode lets the workflow refuse an unsupported combination when it is built, before a run gives a wrong answer. Adding a mode before a model uses it would be code no configuration selects (`add-external-model-integration`, D5).

### D5: State: the base class writes two counters, the wrapper owns the rest

In `accept()`, the base class writes two fields on the wrapper's state: `trial_solves` (trials since the last accept) and `solve_seconds` (the wall time of their backend calls), both `LockedState[float]`. It requires them through a protocol and does not own the state class. Each wrapper keeps its own `*State` and `*History` pair, so `RaftWrapperState` and `RaftWrapperHistory` keep their fields and their order, and `results.yml` and `.smry.csv` keep their layout. Every other field is the model's: the exchanged values on each trial, diagnostics and profiles on accept.

Alternative considered: a base state class that each wrapper's state inherits. Rejected: dataclass inheritance puts the base fields first, which reorders RAFT's state in `results.yml` and gains nothing.

### D6: Errors and checks

The base class translates no errors. The checks split by what they need:

- **The backend** maps the failures its model documents to TANGO errors that carry the time window and the inputs (RAFT: `TimestepError` to `ConvergenceError`), and runs the checks that need the model's own reports (RAFT: the condition each end held, and steps accepted at `timestep_min`).
- **The wrapper** checks the exchanged values in a hook the base class calls before it records a trial as pending (RAFT: the mass rate at both ends against the loop's, and a liquid outlet).

Any other exception propagates unchanged, as `Workflow` does with errors raised in `init()`. The `out_of_range` policy of `add-external-model-integration` stays in the wrappers that have validity bounds (RevORC; RAFT has none) and moves into the base class when a second wrapper needs the same code.

Why: a catch-all in the base class would report a bug in TANGO as a failure of the model. Error categories for a process boundary (timeouts, protocol errors) belong to the HTTP backend, later.

### D7: Output files

On the first trial, the base class creates the temporary run directory, registers its removal at exit, and calls the backend's `start` with it and with the output directory, if one was set; `set_output_dir()` and its guard move to the base class. The RAFT backend writes RAFT's config into the run directory and starts `RaftModel`, as `_start()` does today.

`results_export.keep_external_outputs` and `_named_histories` find every component that holds a wrapper, instead of checking for `RaftGroupedSubsurface`. Directories and CSV columns are named after the wrapper's field, so RAFT's stay `<stem>.raft/` and `<name>.raft_<field>`.

### D8: What a component does with its wrapper

A component that holds a wrapper does five things, all in `RaftGroupedSubsurface` today:

1. calls the wrapper's `prepare()` in `init()`;
2. calls the wrapper's `solve()` in its own `solve()`, and turns the result into its outlet and state;
3. calls the wrapper's `accept()` in `accept_timestep()`;
4. includes the wrapper's `state` in `snapshot_convergence_state()` and `restore_convergence_state()`;
5. adds the wrapper's `(state, history)` pair in `_state_history_pairs()`, and sets `keeps_external_state` from the wrapper's trial mode (D4).

These go into `src/tango_core/external/README.md`. They do not become a mixin yet: there is one such component. If RevORC's surface repeats the same code, it moves into a mixin then.

### D9: Tests

Two sets of tests, written first:

- **Backend conformance**, run against every backend with pytest parameters: the RAFT backend on `FakeRaftModel`, and a minimal stand-in backend whose model has real state across steps (a loop that cools a lumped rock volume). The same inputs give the same result whatever trials came before; a commit advances the model by the committed trial; a failed trial leaves the committed state unchanged. A later HTTP backend runs the same tests.
- **Wrapper lifecycle**, run against `RaftWrapper` and a minimal wrapper on the stand-in backend: repeated trials do not advance time; `accept()` without a pending trial raises; `accept()` advances time by the last trial's length and resets the counters; a failed trial, in the backend or in the wrapper's checks, leaves no trial pending; no model is started before the first trial; `set_output_dir()` after the first trial raises.
- **Messages**: a non-finite value is rejected when a message is built, and the JSON Schema of each message lists its fields and units.

Against today's `RaftWrapper` the wrapper tests pass, except the failed-trial case, which fails until the base class enforces D2 rule 5.

## Interface sketch

Illustrative; the signatures are settled in review.

```python
class InjectionWellheadInputs(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    mass_rate: float
    """Mass rate into the loop (kg/s)."""
    temperature: float
    """Temperature of the injected fluid (K)."""


class LoopTrialInputs(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    injection_wellhead: InjectionWellheadInputs
    production_wellhead: ProductionWellheadInputs
    """Pressure the loop delivers at the production wellhead (Pa)."""


class ModelBackend(Protocol[SetupT, SettingsT, InputsT, ResultT]):
    """One way of reaching a model: in process today, over HTTP later (D1)."""

    def describe(self, setup: SetupT) -> SettingsT: ...
    def start(self, run_dir: Path, output_dir: Path | None) -> None: ...
    def trial(self, t_start: float, t_end: float, inputs: InputsT) -> ResultT: ...
    def commit(self) -> None: ...


class TrialMode(StrEnum):
    """How a model's trials relate to its accepted state (D4)."""

    REPEATABLE = "repeatable"


class ExternalModelWrapper(BaseModel, StateMethods, ABC, Generic[SetupT, SettingsT, InputsT, ResultT]):
    """The lifecycle every external-model wrapper shares (D2)."""

    trial_mode: ClassVar[TrialMode]

    def set_output_dir(self, directory: Path) -> None: ...
    def accept(self) -> None: ...

    # Called by each wrapper's own prepare() and solve()
    def _open(self, common: Common, setup: SetupT) -> SettingsT: ...
    def _trial(self, inputs: InputsT, dt_seconds: float) -> ResultT: ...

    # Written by each model's wrapper
    @abstractmethod
    def _backend(self) -> ModelBackend[SetupT, SettingsT, InputsT, ResultT]: ...
    @abstractmethod
    def _check_settings(self, common: Common, settings: SettingsT) -> None: ...
    @abstractmethod
    def _check_result(self, inputs: InputsT, result: ResultT) -> None: ...
```

## How a second model plugs in

1. Agree the partner change and the readiness items with the model's authors (`add-external-model-integration`).
2. Define its four messages as frozen pydantic models (D3), and its trial mode (D4).
3. Write its backend, implementing `ModelBackend`, in `src/tango_core/external/<model>_wrapper.py`, the only module that imports the package.
4. Write the wrapper in the same module: its signatures in TANGO's terms, the conversions to and from the messages, the three hooks, and its `*State` and `*History` with the two counters (D5).
5. Write or extend the component, with the five duties of D8.
6. Add the backend to the conformance tests and the wrapper to the lifecycle tests (D9), and add the reproduction test that `add-external-model-integration` requires.

## Risks / Trade-offs

- **One example.** An interface drawn from RAFT alone may fit the next model badly. RevORC's design (#158) is the check: D3, D4 and its batch trial are written so that its backends fit.
- **More moving parts for one model.** Today one class drives RAFT; after this change a wrapper, a backend and four messages do. The split pays off with the second backend or the second model, which are both planned (#158, and the HTTP path).
- **Messages cost a validation per trial.** Building a pydantic model per trial is microseconds against RAFT's solve, and one call per batch for RevORC.
- **Error messages must stay as they are.** The settings checks move from the template reader into the wrapper; `tests/unit/test_raft_wrapper.py` matches parts of their text and must pass unchanged.
- **`solve_seconds` changes meaning slightly.** The base class times the backend's whole trial, which includes the RAFT backend's mapping and checks; today only RAFT's own call is timed. Its docstring changes with it.
- **The results export changes.** D7 touches how output directories and CSV columns are found. The RAFT outputs in `tasks.md` are the guard.

## Open Questions

1. Does RevORC's wrapper (#158) move onto the base class in this change, before MS4.2, or after it? This decides whether `stateless` lands now.
2. Does "`results.yml` must not change" (#162) mean the same values, with wall time excluded?
3. One wrapper per physics contract, or one per model? This change keeps one per model, as `add-external-model-integration` says. With one per contract (the subsurface loop, the surface plant), a second loop model, such as MOOSE over HTTP, would reuse the loop wrapper with its own backend and need no new wrapper in TANGO. The rule that only one module imports each package would still hold, in the backend's module. The messages in D3 are named after the loop, not after RAFT, so either answer keeps them.
4. Forward-only models: rejected when `injection_mode` is set, allowed without it (D4). Agreed, or should lagged coupling be designed now?
5. A process boundary as one more backend behind `ModelBackend` (D1). Agreed as the direction, with no HTTP code in this change?
6. Should the `out_of_range` policy go into the base class now, or after RevORC shows the shared code (D6)?
7. Names: `ExternalModelWrapper` and `ModelBackend` in `src/tango_core/external/model_wrapper.py`?
