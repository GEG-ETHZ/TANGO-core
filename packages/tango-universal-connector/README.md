# TANGO universal connector: an external model over HTTP

An experimental package of TANGO-core, on the branch `exp/universal-connector-prototype`: the
process boundary proposed in PR #165 (OpenSpec change `add-external-model-wrapper-base`, D1),
a model in another process, reached through the same `ModelBackend` as a model in TANGO's own
process. It is a proposal to look at, not a decision.

It has two sides, in two packages of TANGO-core's uv workspace, so a model can run in its own
environment:

- **The model's side** is TANGO's module SDK, `packages/tango-module-sdk/`: the contracts
  (pydantic only) and the server, which serves any in-process model of one contract. It needs no
  TANGO-core; a module's server installs only the SDK, and TANGO-core depends on its contracts.
  See its README.
- **TANGO's side** is this package, `packages/tango-universal-connector/`, with its own
  dependencies (httpx), which a plain `uv sync` of TANGO-core does not install. It uses TANGO-core only through `tango_core.external`:
  `ExternalModelWrapper` and `ModelBackend`, and `grouped_subsurface`'s external variant,
  which reaches a module on a server through this package when the modules file says so
  (described below).

Each module type has its own contract, and the same server serves every module of that type:
`subsurface-loop` for a reservoir loop such as RAFT (trials and commits from a committed state),
and `surface-plant` for a plant at the surface such as RevORC (batches of operating points,
nothing kept between calls). `docs/architecture/index.md` keeps HTTP code out of this
repository, so where the connector goes on `main` is still open.

## What the prototype shows

1. **RAFT behind a server gives the same results as RAFT in TANGO's process.** TANGO's RAFT
   example, run with the real RAFT both ways, agrees in every value (table below).
2. **A wrapper needs no change when its model moves to another process.** TANGO's own
   wrapper lifecycle tests (`tests/unit/test_model_wrapper_lifecycle.py` in TANGO-core) pass,
   unchanged, with RAFT's wrapper reaching RAFT (as `FakeRaftModel`) on a server over a real
   socket, and with the stand-in wrapper's backend swapped for `HttpBackend`.
3. **The HTTP path keeps the same contract as the in-process one.** TANGO's backend
   conformance tests (`tests/unit/test_model_backend_conformance.py`) pass, unchanged,
   against the stand-in loop behind the server.
4. **The API is TANGO's message models.** Request and answer bodies are `LoopSetup`,
   `LoopSettings`, `LoopTrialInputs` and `LoopTrialResult` inside a small envelope, so the
   OpenAPI document (`/openapi.json`, `/docs`) is generated from them, field docstrings
   included, and both sides validate with the same rules. The SDK publishes each kind's
   document as a file (`packages/tango-module-sdk/openapi/`).

5. **A second module type uses the same SDK.** RevORC, served from its own environment
   (`modules/revorc/`, with the versions it was tested with), gives exactly the same results
   over HTTP as in its own process (table below).

A commit that never reaches the server, injected for a check, fails three of TANGO's own
tests and four of the HTTP tests here, so those tests do exercise the wire.

## RAFT in process and over HTTP

TANGO's RAFT example (`templates/AGS_ORC_electric_raft.yml`), 3 simulated years with RAFT
v0.2.1, run twice with `tango_core run --save-dir`, one run after the other on the same
machine: once with RAFT in TANGO's process, once with RAFT behind
its server (then `tango-universal-connector-serve-raft`, now the RAFT module's `tango-raft-serve`). The two configs differed in one line, `raft.server_url` (now the configs are the same, and only the modules files differ).
Measured on 2026-12-01, when the connector was still a separate project (with `make demo`, now
`just demo-connector`):

| Run | Production temperature per year (K) | RAFT trials per year | LCOE (USD/kWh) | Wall time (s) |
|---|---|---|---|---|
| RAFT in process | 436.793, 402.376, 401.409 | 4, 4, 3 | 4.641918 | 259 |
| RAFT over HTTP | 436.793, 402.376, 401.409 | 4, 4, 3 | 4.641918 | 263 |

- `results.yml`, `smry.csv` and `econ.csv` agree exactly in every value, RAFT's step
  statistics and well profile included. Left out of the comparison: wall-time fields, and the
  `server_url` setting itself, which `results.yml` echoes.
- The in-process run also matches the same run before step 5, which matched TANGO-core
  `main`: only the new `server_url` key differs.
- Rerun on 2026-12-03 with `just demo-connector`, after the move into TANGO-core: the same
  values, and 0 differences between the two runs. Its wall times (294 s in process, 288 s over
  HTTP) are not comparable with the table, because other checks ran on the machine meanwhile.

Where the time went, from the same two runs:

| Run | Total (s) | TANGO process (s) | Between the processes (s) | RAFT (s) |
|---|---|---|---|---|
| RAFT in process | 258.9 | 4.4 | none | 254.5 |
| RAFT over HTTP | 262.6 | 1.0 | 0.03 | 261.6 |

- Over HTTP, the server reports its own time in each answer's `Server-Timing` header, and
  the client times each call from sending the request to having the whole answer. The
  difference is the time between the processes: 0.03 s for 27 calls (11 trials, 11
  diagnostics requests, 3 commits, and opening the session), about 1 ms per call.
- TANGO's share is the rest of the run: start-up, the plant model, the convergence loop and
  writing the results. In process, it also holds RAFT's start-up, diagnostics and commits,
  which TANGO's `solve_seconds` does not time; over HTTP those are part of the server's time.
- The totals differ by 1.4 %, within the spread of earlier runs of the same example.

## RevORC in its process and over HTTP

`just demo-revorc` evaluates a representative year of 288 ORC hours (12 months of 24 hours,
105 °C brine at 18 bar and 6 kg/s, ambient temperature following the seasons and the day around
9.7 °C) with RevORCHP-SM 1.0.2 in its own environment, five times each way: in RevORC's process,
and from TANGO's process through `HttpSurfacePlantBackend` to `tango-revorc-serve`. Measured on
2026-12-08:

| Measure | In RevORC's process | Over HTTP from TANGO's process |
|---|---:|---:|
| First evaluation of the 288 points (s) | 5.035 | 5.098 |
| Mean of the five evaluations (s) | 5.060 | 5.100 |
| Server's own time per evaluation (s) | | 5.098 |
| Between the processes per evaluation (s) | | 0.002 |

- The 288 results and the session's settings agree exactly, and repeated evaluations give
  identical results both ways.
- Between the processes (the network, HTTP, and JSON both ways) costs about 2 ms per batch,
  0.04 % of a call. RevORC's own evaluation dominates: about 17 ms per point, because its
  `predict_batch` runs scikit-learn once per point and output (18 outputs, 5,184 calls for the
  batch). That is RevORC's code, and the same with or without the connector.

## Running RAFT over HTTP

A TANGO config names the module and its template, and nothing about where it runs:

```yaml
components:
  grouped_subsurface:
    type: grouped_subsurface
    variant: external
    module: raft
    template: config_example_AGS_coupled_single.yaml
```

The modules file says where it runs (`tango_core.external.modules_file`). On a server already
running:

```yaml
raft:
  run: running_server
  url: http://127.0.0.1:8765
```

From the repository root:

```sh
# Serve RAFT (modules/raft); the server reads the templates in its template folder, with their meshes.
just setup-raft
uv run tango-raft-serve --template-dir modules/raft/templates

# Run TANGO with the connector installed, so it can reach the server.
uv run --package tango-universal-connector tango_core run my_config.yml --save-dir results/ --modules my_modules.yml
```

With `run: start_server`, a `command`, a `port` and the `template_dir`, TANGO starts the server
itself for the run and stops it when the run ends; `modules/modules.yml` shows the entry for
RAFT.

`just demo-connector` does both runs of the comparison above and writes `demo/out/summary.md`
and `demo/out/timings.json` in this folder.
RAFT's own output files (VTKs, flow logs) stay on the server; `--save-dir` says so in a
warning and saves the rest as usual.

## What the connector needs from TANGO-core

On the same branch, in `src/tango_core/`:

- **The RAFT module** (`modules/raft`, not in `src/tango_core/`): `RaftBackend.diagnostics()`
  reports RAFT's well profile and step statistics of a trial as the subsurface-loop contract's
  `LoopTrialDiagnostics`. In process, TANGO reaches it through the loop adapter; over HTTP the
  message arrives as JSON and validates into the same message, so both record the same values.
- **A module on a server** (`tango_core.external.loop_connection`): when the modules file says
  `start_server` or `running_server`, the loop wrapper's backend is this package's
  `HttpBackend`, imported only then. The `tango_core` package gains no HTTP code;
  without this package installed, the setting is a `ConfigError` when the workflow is built.
- **`results_export.keep_external_outputs`:** skips a RAFT that runs on a server, with a warning.
- **`tango_core.external.in_process`:** each kind's in-process adapter
  (`InProcessLoopBackend`, `InProcessSurfacePlantBackend`), with the same operations as this
  package's clients, and `MODEL_ERROR_TYPES`, which both use, so a module's failure raises the
  same TANGO error in process and over HTTP. RAFT in process runs through the loop adapter.
- **`tango_core.external.modules.load_module`:** finds an installed module by its registered
  name (the `tango.modules` entry-point group) and checks its kind.
- **`ExternalModelWrapper._record_trial`**, a fifth hook: the wrapper records a trial, RAFT's
  diagnostics included, before the trial counts as pending, so a failed read leaves nothing to
  accept (design rule D2.5).

## Layout

| File | What it holds |
|---|---|
| `../tango-module-sdk/` | The model's side: the envelope, the `subsurface-loop` and `surface-plant` contracts, the sessions and the server; no TANGO-core |
| `src/tango_universal_connector/client.py` | `HttpBackend`: TANGO's `ModelBackend` over HTTP; `connect(url, log_level)`, which opens each session with the module's log level when one is given; the plumbing every client shares |
| `src/tango_universal_connector/plant_client.py` | `HttpSurfacePlantBackend`: a surface-plant module over HTTP; `connect_surface_plant(url, log_level)` |
| `src/tango_universal_connector/errors.py` | Errors across the boundary, in both directions |
| `src/tango_universal_connector/timing.py` | Each backend's call timings by route, with the server's part from the `Server-Timing` header |
| `demo/run_raft_demo.py` | Runs TANGO's RAFT example in process and over HTTP, and compares |
| `demo/compare_results.py` | Compares two result sets value by value, wall time skipped |
| `demo/time_breakdown.py` | Splits each run's time into TANGO, between the processes, and RAFT |
| `demo/run_revorc_demo.py` | Evaluates a representative year with RevORC in its process and over HTTP, and compares |
| `demo/processes.py` | The processes the demos start: a model server, and commands run to their end |
| `tests/test_http_raft.py` | RAFT's wrapper over real HTTP: TANGO's lifecycle tests and a whole workflow |
| `tests/test_http_conformance.py` | TANGO's conformance tests, run over HTTP |
| `tests/test_http_lifecycle.py` | TANGO's lifecycle tests with the stand-in, run over HTTP |
| `tests/test_http_protocol.py` | What only a process boundary needs: sessions, trial ids, errors, lost answers |
| `tests/test_http_log_level.py` | The module's log level TANGO sends with a session holds for that session alone |
| `tests/test_timing.py` | The `Server-Timing` header on every answer, and the backend's call timings |
| `tests/test_surface_plant.py` | The surface-plant contract over real HTTP, with a stand-in plant |
| `tests/test_run_raft_demo.py`, `test_time_breakdown.py`, `test_compare_results.py` | The RAFT demo: its processes, its time breakdown, its comparison |
| `tests/test_run_revorc_demo.py` | The RevORC demo: its year, its comparison, its timings |
| `../../modules/revorc/` | The RevORC server, a uv project of its own: RevORC behind the surface-plant contract |

## The REST API

| `ModelBackend` | HTTP |
|---|---|
| `describe(setup)` | `GET /v1/info` (contract `subsurface-loop`, version `2`), then `POST /v1/sessions` with `LoopSetup` (the template's name and the loop's geometry); answers `LoopSettings` |
| `start(run_dir, output_dir)` | nothing on the wire: the server starts the model on the session's first trial |
| `trial(t_start, t_end, inputs)` | `POST /v1/sessions/{session_id}/trial` with a new trial id and `LoopTrialInputs`; answers `LoopTrialResult` |
| `commit()` | `POST /v1/sessions/{session_id}/commit` naming that trial id |
| (boundary only) `status()` | `GET /v1/sessions/{session_id}/status`: resolves a commit whose answer was lost |
| (boundary only) `close()` | `DELETE /v1/sessions/{session_id}`: releases the model and its run directory; also runs when the backend goes away or the process exits; an unknown session changes nothing |
| `diagnostics()` | `GET /v1/sessions/{session_id}/diagnostics`: `LoopTrialDiagnostics` for the pending trial, an optional well profile and statistics under the model's own names and units; empty for a model that reports none |

A stateless contract (`surface-plant`) has no trials: after `GET /v1/info` and `POST /v1/sessions`
with the module's setup, each `POST /v1/sessions/{session_id}/evaluate` sends a batch of inputs
and answers one result per input, and sending it again gives the same answer.

The server enforces the lifecycle a wrapper follows in process: a trial must start at the
committed time, trial ids must increase, and only the pending trial can be committed.
Committing the last committed trial again changes nothing, so a lost answer is safe to
resolve. An unexpected failure answers with its type only; the details go to the server's log.
Every answer carries a `Server-Timing` header with the server's time for the request.

| Error kind | HTTP | Raised in TANGO as |
|---|---|---|
| `configuration` | 422 | `ConfigError` |
| `convergence` | 422 | `ConvergenceError` |
| `physics` (any other TANGO error) | 422 | `ComponentSolveError` |
| `protocol` (malformed, out of order, unknown session) | 400, 409, 404 | `ExternalProtocolError` |
| `infrastructure` (unreachable, timeout, crash) | 500 or none | `ExternalExecutionError` |

## Running the checks

From the repository root:

```sh
uv sync --all-packages --group raft   # TANGO-core, the module SDK, this package, the RAFT module and RAFT (from GEG-ETHZ/RAFT on GitHub)
just typecheck-sdk                    # the module SDK: mypy strict on sources and tests; ty on sources
just test-sdk                         # the module SDK's own tests
just typecheck-connector              # mypy strict on sources, tests and demo; ty on sources
just test-connector                   # the tests; RAFT runs as FakeRaftModel
just demo-connector                   # real RAFT, about 9 minutes: the two runs go one after the other
just test-revorc                      # the RevORC server's tests, against RevORC, in RevORC's environment
just typecheck-revorc                 # mypy strict on the RevORC server, in RevORC's environment
just demo-revorc                      # RevORC in its process and over HTTP, about a minute
```

`just check` runs TANGO-core's checks and then the first four; CI has a job for the SDK and this
package, and ruff covers both with the rest of the repository.
The RevORC recipes are in neither `just check` nor CI: they build RevORC's environment, with
RevORCHP-SM from its GitHub repository.

## Questions for review

Points where the prototype had to choose something PR #165 leaves open:

1. **Boundary failures are not TANGO errors.** `ExternalExecutionError` and
   `ExternalProtocolError` derive from `RuntimeError`, so an optimizer never counts an
   unreachable server as an infeasible design. Is that the behaviour we want?
2. **Output files stay on the server.** `start` refuses a local `output_dir`, and
   `--save-dir` leaves RAFT's VTKs and flow logs on the server with a warning. Should the
   server offer them for download instead?
3. **Error kinds.** Is `configuration` / `convergence` / `physics` enough, or should
   `SaturationError` and `WellPressureCollapseError` keep their own kinds?
4. **One request at a time.** One lock serialises the server, so `status` waits for a
   running trial. Enough for one TANGO run per server?
5. **Sessions live in memory.** A server restart loses them. A backend releases its session
   when it goes away or its process exits, but nothing expires a session whose client was
   killed outright, or one whose `POST /v1/sessions` answer was lost on the way back.
6. **The contract's name.** `subsurface-loop`, version `1`, names the physics rather than
   the model, which fits either answer to open question 3 of the design (one wrapper per
   contract or per model).
7. **Model diagnostics.** Settled: they are part of the subsurface-loop contract
   (`LoopTrialDiagnostics`). The well profile is optional, and the statistics carry the
   module's own names and units, which TANGO records and exports without interpreting.
8. **Choosing the backend.** Settled: the modules file says per module how it runs
   (`in_process`, `start_server` or `running_server`); the scenario names only the module, by
   the name its package registers (an entry point), and its template.

## Not in this prototype

Authentication and encryption (the server listens on the local machine only), timeouts
and retries chosen per model (`connect` waits up to an hour per answer), several TANGO
runs sharing one server, and a model in another language.
