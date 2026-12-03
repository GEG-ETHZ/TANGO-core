# TANGO universal connector: an external model over HTTP

An experimental package of TANGO-core, on the branch `exp/universal-connector-prototype`: the
process boundary proposed in PR #165 (OpenSpec change `add-external-model-wrapper-base`, D1),
a model in another process, reached through the same `ModelBackend` as a model in TANGO's own
process. It is a proposal to look at, not a decision.

It lives in `packages/tango-universal-connector/` as a member of TANGO-core's uv workspace,
with its own dependencies (FastAPI, uvicorn, httpx), which a plain `uv sync` of TANGO-core does
not install. It uses TANGO-core only through `tango_core.external`: `ExternalModelWrapper`,
`ModelBackend` and the loop messages, onto which the same branch moves `RaftWrapper` with
unchanged results, and the prototype-only `raft.server_url` setting described below.
`docs/architecture/index.md` keeps HTTP code out of this repository, so where the connector
goes on `main` is still open.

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
4. **The API is TANGO's message models.** Request and answer bodies are `LoopGeometry`,
   `LoopSettings`, `LoopTrialInputs` and `LoopTrialResult` inside a small envelope, so the
   OpenAPI document (`/openapi.json`, `/docs`) is generated from them, field docstrings
   included, and both sides validate with the same rules.

A commit that never reaches the server, injected for a check, fails three of TANGO's own
tests and four of the HTTP tests here, so those tests do exercise the wire.

## RAFT in process and over HTTP

TANGO's RAFT example (`templates/AGS_ORC_electric_raft.yml`), 3 simulated years with RAFT
v0.2.1, run twice with `tango_core run --save-dir`, one run after the other on the same
machine: once with RAFT in TANGO's process, once with RAFT behind
`tango-universal-connector-serve-raft`. The two configs differ in one line, `raft.server_url`.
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

## Running RAFT over HTTP

A TANGO config reaches RAFT on a server with one more line in its `raft:` block:

```yaml
components:
  grouped_subsurface:
    variant: raft
    raft:
      template: templates/raft/config_example_AGS_coupled_single.yaml
      server_url: http://127.0.0.1:8765   # prototype only
```

From the repository root:

```sh
# Serve RAFT; the server reads its own copy of the template, with its mesh.
uv run --package tango-universal-connector --group raft \
    tango-universal-connector-serve-raft --template templates/raft/config_example_AGS_coupled_single.yaml

# Run TANGO with the connector installed, so raft.server_url can reach the server.
uv run --package tango-universal-connector tango_core run my_config.yml --save-dir results/
```

`just demo-connector` does both runs of the comparison above and writes `demo/out/summary.md`
and `demo/out/timings.json` in this folder.
RAFT's own output files (VTKs, flow logs) stay on the server; `--save-dir` says so in a
warning and saves the rest as usual.

## What the connector needs from TANGO-core

On the same branch, in `src/tango_core/`:

- **`raft_messages.py`:** RAFT's step statistics and well profile of a trial as one message,
  `RaftTrialDiagnostics`. `RaftBackend.diagnostics()` returns it in process; over HTTP it
  arrives as JSON and `RaftWrapper` validates it into the same message, so both record the
  same values.
- **`RaftWrapper.server_url`** (prototype only): with it set, the wrapper's backend is this
  package's `HttpBackend`, imported only then. The `tango_core` package gains no HTTP code;
  without this package installed, the setting is a `ConfigError` when the workflow is built.
- **`results_export.keep_external_outputs`:** skips a RAFT that runs on a server, with a warning.
- **`ExternalModelWrapper._record_trial`**, a fifth hook: the wrapper records a trial, RAFT's
  diagnostics included, before the trial counts as pending, so a failed read leaves nothing to
  accept (design rule D2.5).

## Layout

| File | What it holds |
|---|---|
| `src/tango_universal_connector/wire.py` | The envelope: contract and version, session, trial id, status, error body |
| `src/tango_universal_connector/client.py` | `HttpBackend`: TANGO's `ModelBackend` over HTTP; `connect(url)` |
| `src/tango_universal_connector/sessions.py` | The server's sessions and the lifecycle rules it enforces; no HTTP |
| `src/tango_universal_connector/server.py` | `create_app(model_factory, model_name)`: serves any in-process `ModelBackend` of the loop |
| `src/tango_universal_connector/serve_raft.py` | `tango-universal-connector-serve-raft`: serves RAFT |
| `src/tango_universal_connector/errors.py` | Errors across the boundary, in both directions |
| `src/tango_universal_connector/timing.py` | The `Server-Timing` header, and each backend's call timings by route |
| `demo/run_raft_demo.py` | Runs TANGO's RAFT example in process and over HTTP, and compares |
| `demo/compare_results.py` | Compares two result sets value by value, wall time skipped |
| `demo/time_breakdown.py` | Splits each run's time into TANGO, between the processes, and RAFT |
| `tests/test_http_raft.py` | RAFT's wrapper over real HTTP: TANGO's lifecycle tests and a whole workflow |
| `tests/test_http_conformance.py` | TANGO's conformance tests, run over HTTP |
| `tests/test_http_lifecycle.py` | TANGO's lifecycle tests with the stand-in, run over HTTP |
| `tests/test_http_protocol.py` | What only a process boundary needs: sessions, trial ids, errors, lost answers |
| `tests/test_timing.py` | The `Server-Timing` header and the backend's call timings |
| `tests/test_run_raft_demo.py`, `test_time_breakdown.py`, `test_compare_results.py` | The demo: its processes, its time breakdown, its comparison |

## The REST API

| `ModelBackend` | HTTP |
|---|---|
| `describe(setup)` | `GET /v1/info` (contract `subsurface-loop`, version `1`), then `POST /v1/sessions` with `LoopGeometry`; answers `LoopSettings` |
| `start(run_dir, output_dir)` | nothing on the wire: the server starts the model on the session's first trial |
| `trial(t_start, t_end, inputs)` | `POST /v1/sessions/{session_id}/trial` with a new trial id and `LoopTrialInputs`; answers `LoopTrialResult` |
| `commit()` | `POST /v1/sessions/{session_id}/commit` naming that trial id |
| (boundary only) `status()` | `GET /v1/sessions/{session_id}/status`: resolves a commit whose answer was lost |
| (boundary only) `close()` | `DELETE /v1/sessions/{session_id}`: releases the model and its run directory; also runs when the backend goes away or the process exits; an unknown session changes nothing |
| (model-specific) `diagnostics()` | `GET /v1/sessions/{session_id}/diagnostics`: the model's own report on the pending trial (RAFT: `RaftTrialDiagnostics`) |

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
uv sync --all-packages --group raft   # TANGO-core, this package and RAFT (from GEG-ETHZ/RAFT on GitHub)
just typecheck-connector              # mypy strict on sources, tests and demo; ty on sources
just test-connector                   # the tests; RAFT runs as FakeRaftModel
just demo-connector                   # real RAFT, about 9 minutes: the two runs go one after the other
```

`just check` runs TANGO-core's checks and then the first two; CI has a job for this package, and
ruff covers it with the rest of the repository.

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
7. **Model diagnostics.** RAFT's statistics and well profile cross the wire through one
   model-specific endpoint whose JSON the model's wrapper validates. Should diagnostics be
   part of each contract instead, or optional?
8. **Choosing the backend.** `raft.server_url` is one setting on RAFT's block that makes
   TANGO import this package. Should the choice be a setting per component, a plugin entry
   point, or something else?

## Not in this prototype

Authentication and encryption (the server listens on the local machine only), timeouts
and retries chosen per model (`connect` waits up to an hour per answer), several TANGO
runs sharing one server, and a model in another language.
