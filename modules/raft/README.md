# RAFT module: a subsurface-loop module of TANGO

RAFT ([GEG-ETHZ/RAFT](https://github.com/GEG-ETHZ/RAFT)), a wellbore and rock simulator, behind
the `subsurface-loop` contract of TANGO's module SDK (`packages/tango-module-sdk`). The package
needs the SDK, never tango-core. It registers itself as `raft` under the `tango.modules`
entry-point group (`tango_raft_module.module:RAFT`), so TANGO can run it in its own process, and
`tango-raft-serve` serves it over the contract's REST API.

The module's templates are RAFT config files with their meshes, in its template folder
`modules/raft/templates/` (for example `config_example_AGS_coupled_single.yaml`); TANGO names one
when it opens a session. RAFT's console output follows the
package's log level: DEBUG gives RAFT's `full` output, INFO `lite`, WARNING and above `quiet`.
TANGO sets that level apart from its own (`tango_core run --module-log-level raft=DEBUG`), in its
process and on the server, where it travels with the session; a server's `--log-level` applies to
sessions that ask for none.

## Running it

RAFT itself is this package's `raft` extra. From the repository root:

```sh
just setup-raft                         # TANGO's environment with this module and RAFT
uv run tango-raft-serve --template-dir modules/raft/templates
```

The server listens on `127.0.0.1:8765` by default, with no authentication.

## Layout

| File | What it holds |
|---|---|
| `src/tango_raft_module/backend.py` | `RaftBackend`: RAFT under the subsurface-loop contract; the template and result checks |
| `src/tango_raft_module/module.py` | `RAFT`, the module's entry |
| `src/tango_raft_module/serve.py` | `tango-raft-serve` |
| `tests/` | The module on TANGO's fake RAFT (`tests/fake_raft_model.py` at the repository root): its entry, its errors, its server |

TANGO's own tests of RAFT through `grouped_subsurface`'s external variant (`module: raft`) stay in the repository's `tests/`.

## Running the checks

From the repository root: `just typecheck-raft-module` and `just test-raft-module`; `just check`
runs both.
