# `tango_core.config`

This package holds the logic that works on a config without building or running a workflow. A program imports it when it needs to know what TANGO makes of a config but does not simulate it. It is meant, for example, for a web server that shows the values a config leaves out and must answer without loading a solver, or for a script that edits a config before a sweep.

## The ideas you need

**Importing it loads no solver.** `import tango_core.config` loads neither CoolProp, TESPy, numpy, nor scipy, and none of `tango_core.components`, `tango_core.orchestrators`, and `tango_core.workflows`. It costs a fraction of the time and memory that `import tango_core.workflows` does, which is why a server process can afford it.

**The rule that keeps it so.** A module in this package imports only the standard library, `tango_core.core.constants`, `tango_core.core.errors`, and other modules of this package. [`tests/unit/test_config_is_light.py`](https://github.com/GEG-ETHZ/TANGO-core/blob/main/tests/unit/test_config_is_light.py) imports every module here in a fresh process and fails when a solver library or one of the heavy packages was loaded. A new module is covered without a change to the test.

**What belongs here.** Logic that is TANGO's own, takes a config as a plain `dict`, and is useful without a run. Logic that needs a built component or a solved state belongs in `workflows/` or with the component.

**Import from the package.** The public names are re-exported by `tango_core.config`; that is the path other programs use.

## Reference

| Name | Does |
|---|---|
| `resolve_linked_quantities` | Returns a copy of a config with every linked value filled in, and raises `ConfigError` when two given values disagree. `Workflow.__init__` calls it first |
| `expunge_linked_quantities` | Removes the derived values from a config, so that one source value can be edited |
| `ConfigError`, `TangoError` | The error types, re-exported from `core/errors.py` |

The relations between linked values are listed in the docstring of [`linked_quantities.py`](https://github.com/GEG-ETHZ/TANGO-core/blob/main/src/tango_core/config/linked_quantities.py).
