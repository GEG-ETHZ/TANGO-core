# TANGO connector prototype: an external model over HTTP

A local prototype of the process boundary proposed in TANGO-core PR #165 (OpenSpec change
`add-external-model-wrapper-base`, D1): a model in another process, reached through the same
`ModelBackend` as a model in TANGO's own process. It is a proposal to look at, not a decision.

It depends on the TANGO-core prototype branch `exp/universal-connector-prototype`, checked
out next to this folder as `tango-core-connector-prototype` (see `[tool.uv.sources]` in
`pyproject.toml`). That branch adds `ExternalModelWrapper`, `ModelBackend` and the loop
messages, and moves `RaftWrapper` onto them with unchanged results.

## What the prototype shows

1. **A wrapper needs no change when its model moves to another process.** TANGO's own
   wrapper lifecycle tests (`tests/unit/test_model_wrapper_lifecycle.py` in TANGO-core) pass,
   unchanged, with the stand-in wrapper's backend swapped for `HttpBackend`.
2. **The HTTP path keeps the same contract as the in-process one.** TANGO's backend
   conformance tests (`tests/unit/test_model_backend_conformance.py`) pass, unchanged,
   against the stand-in loop behind the server.
3. **The API is TANGO's message models.** Request and answer bodies are `LoopGeometry`,
   `LoopSettings`, `LoopTrialInputs` and `LoopTrialResult` inside a small envelope, so the
   OpenAPI document (`/openapi.json`, `/docs`) is generated from them, field docstrings
   included, and both sides validate with the same rules.

A commit that never reaches the server, injected for a check, fails three of TANGO's own
tests and four of the HTTP tests here, so those tests do exercise the wire.

## Layout

| File | What it holds |
|---|---|
| `src/tango_connector/wire.py` | The envelope: contract and version, session, trial id, status, error body |
| `src/tango_connector/client.py` | `HttpBackend`: TANGO's `ModelBackend` over HTTP |
| `src/tango_connector/sessions.py` | The server's sessions and the lifecycle rules it enforces; no HTTP |
| `src/tango_connector/server.py` | `create_app(model_factory, model_name)`: serves any in-process `ModelBackend` of the loop |
| `src/tango_connector/errors.py` | Errors across the boundary, in both directions |
| `tests/test_http_conformance.py` | TANGO's conformance tests, run over HTTP |
| `tests/test_http_lifecycle.py` | TANGO's lifecycle tests, run over HTTP |
| `tests/test_http_protocol.py` | What only a process boundary needs: sessions, trial ids, errors, lost answers |

## The REST API

| `ModelBackend` | HTTP |
|---|---|
| `describe(setup)` | `GET /v1/info` (contract `subsurface-loop`, version `1`), then `POST /v1/sessions` with `LoopGeometry`; answers `LoopSettings` |
| `start(run_dir, output_dir)` | nothing on the wire: the server starts the model on the session's first trial |
| `trial(t_start, t_end, inputs)` | `POST /v1/sessions/{session_id}/trial` with a new trial id and `LoopTrialInputs`; answers `LoopTrialResult` |
| `commit()` | `POST /v1/sessions/{session_id}/commit` naming that trial id |
| (boundary only) `status()` | `GET /v1/sessions/{session_id}/status`: resolves a commit whose answer was lost |
| (boundary only) `close()` | `DELETE /v1/sessions/{session_id}`: releases the model and its run directory; an unknown session changes nothing |

The server enforces the lifecycle a wrapper follows in process: a trial must start at the
committed time, trial ids must increase, and only the pending trial can be committed.
Committing the last committed trial again changes nothing, so a lost answer is safe to
resolve. An unexpected failure answers with its type only; the details go to the server's log.

| Error kind | HTTP | Raised in TANGO as |
|---|---|---|
| `configuration` | 422 | `ConfigError` |
| `convergence` | 422 | `ConvergenceError` |
| `physics` (any other TANGO error) | 422 | `ComponentSolveError` |
| `protocol` (malformed, out of order, unknown session) | 400, 409, 404 | `ExternalProtocolError` |
| `infrastructure` (unreachable, timeout, crash) | 500 or none | `ExternalExecutionError` |

## Running the checks

```sh
make setup   # uv sync
make check   # format check, lint, mypy strict, tests
```

## Questions for review

Points where the prototype had to choose something PR #165 leaves open:

1. **Boundary failures are not TANGO errors.** `ExternalExecutionError` and
   `ExternalProtocolError` derive from `RuntimeError`, so an optimizer never counts an
   unreachable server as an infeasible design. Is that the behaviour we want?
2. **Output files stay on the server.** `start` refuses a local `output_dir` with
   `ConfigError`. Should the server offer the model's files for download instead?
3. **Error kinds.** Is `configuration` / `convergence` / `physics` enough, or should
   `SaturationError` and `WellPressureCollapseError` keep their own kinds?
4. **One request at a time.** One lock serialises the server, so `status` waits for a
   running trial. Enough for one TANGO run per server?
5. **Sessions live in memory.** A server restart loses them, and nothing expires a session
   a client abandoned, or one whose `POST /v1/sessions` answer was lost on the way back.
6. **The contract's name.** `subsurface-loop`, version `1`, names the physics rather than
   the model, which fits either answer to open question 3 of the design (one wrapper per
   contract or per model).

## Not in this prototype

RAFT behind the server (next step), timeouts and retries chosen per model, authentication,
and running the server as its own process.
