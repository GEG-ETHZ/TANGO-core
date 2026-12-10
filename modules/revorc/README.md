# RevORC module: a surface-plant module in its own environment

RevORC, NTUA's reversible ORC / heat-pump module (the surrogate models of
[RevORCHP-SM](https://github.com/trx09009/RevORCHP-SM-1.0.2), Apache-2.0), served over TANGO's
universal connector under the `surface-plant` contract. It runs in its own uv environment, with
the exact versions RevORC was tested with (pandas 3.0.2, scikit-learn 1.8.0), while TANGO keeps
its own (pandas below 3), so neither has to change for the other. This is the separate-process
fallback of TANGO-core's RevORC design (PR #158, D2), built on the connector.

The module installs only TANGO's module SDK (`packages/tango-module-sdk`: the contracts and the
server), never tango-core. It registers itself as `revorc` under the `tango.modules` entry-point
group (`tango_revorc_module.module:REVORC`). Over REST, TANGO reaches its server with
`HttpSurfacePlantBackend` (`evaluate`, `bounds`), from TANGO's side of the connector.

## Running it

From this folder:

```sh
uv sync                                    # RevORC's own environment, with its pins
uv run tango-revorc-serve --port 8766      # serves templates/ until interrupted
```

From the repository root, `just test-revorc` runs the adapter's tests against RevORC itself and
`just typecheck-revorc` runs mypy strict, both in this environment.

TANGO names the module's template when it opens a session; the server reads it from its template
folder (`templates/`, or `--template-dir`) and refuses any name that leads outside that folder.

## What the adapter does

| Contract (SI)                                   | RevORC (native)                                   |
| ----------------------------------------------- | ------------------------------------------------- |
| mode `power` / `heat` / `off`                   | `requested_mode` `ORC` / `HP` / `OFF`             |
| temperatures in K                               | °C                                                |
| brine inlet pressure in Pa                      | bar                                               |
| sink supply and return temperatures             | `temperature_lift_K` (brine inlet to supply), `sink_deltaT_K` (supply to return) |
| validity ranges reported when a session opens   | `validity_bounds(model)["declared_bounds"]`       |
| `within_validity`, `extrapolated`, `violations` | RevORC's `status`, per point                      |

A batch of points goes to RevORC's `predict_batch` in one call. A point lacking an input its mode
needs is a configuration error; a point RevORC refuses (brine that cannot run the ORC, for example)
is a physics error naming the row.

## Compared with TANGO's side

`just demo-revorc`, from the repository root, evaluates a representative year of 288 hours with
RevORC in this process and over HTTP from TANGO's environment: the results agree exactly, and
HTTP adds about 2 ms to a batch that RevORC takes about 5 s to evaluate. The numbers are in the
connector's README (`packages/tango-universal-connector/README.md`).

## Pins

RevORCHP-SM is pinned to commit `9f85ca6` until NTUA tags `v1.0.2`. Its tested environment
(`requirements.txt` at that commit) is pinned exactly in `pyproject.toml`.
