# Errors

TANGO's own error classes are subclasses of `TangoError` (`src/tango_core/core/errors.py`). This page lists them, when each can occur, and whether a config can cause it. What each class means is in its docstring, linked from the first column. A class is a direct subclass of `TangoError` unless its parent is named.

A failure happens at one of three stages:

| Stage | Call |
|---|---|
| Load | `Workflow(config)`, `Workflow.from_file`, `tango_core validate` |
| Run | `Workflow.run()` |
| Optimization | `Minimization.run()` |

`tango_core run` turns the stage into its exit code, see [Run a simulation](../guides/run.md#exit-codes).

## Classes

| Class | Stage | Raised in | Cause |
|---|---|---|---|
| [`ConfigError`](core.md#tango_core.core.errors.ConfigError) | load; run, for a check that needs solved values; optimization | `workflows/`, `core/component.py`, `components/`, `orchestrators/`, `external/raft_wrapper.py`, `phase_diagrams.py`, `pymoo_api.py` | config |
| [`InertParameterError`](core.md#tango_core.core.errors.InertParameterError)<br/>a `ConfigError` | optimization | `pymoo_api.py` | optimization setup |
| [`ConvergenceError`](core.md#tango_core.core.errors.ConvergenceError) | run | `core/numerics.py`, `orchestrators/system_bc_iteration.py`, `components/well/grouped_subsurface.py`, `external/raft_wrapper.py` | config |
| [`TESPyConvergenceError`](core.md#tango_core.core.errors.TESPyConvergenceError)<br/>a `TESPyError` and a `ConvergenceError` | run | `components/surface/graph.py` | config |
| [`TESPyCoolPropError`](core.md#tango_core.core.errors.TESPyCoolPropError)<br/>a `TESPyError` and a `CoolPropError` | run | `components/surface/graph.py` | config |
| [`CoolPropError`](core.md#tango_core.core.errors.CoolPropError) | run | `core/fluid_state.py`; the orchestrators add the step and the component | config |
| [`SaturationError`](core.md#tango_core.core.errors.SaturationError) | run | `components/well/numerical.py`, `external/raft_wrapper.py` | config |
| [`WellPressureCollapseError`](core.md#tango_core.core.errors.WellPressureCollapseError) | run | `components/well/numerical.py` | config |
| [`FrackingViolationError`](core.md#tango_core.core.errors.FrackingViolationError) | run, under `injection_mode: manual-fracking-check` | `orchestrators/system_bc_iteration.py` | config |
| [`InvalidPowerStateError`](core.md#tango_core.core.errors.InvalidPowerStateError) | run | `components/surface/graph.py`, `components/well/numerical.py`, `components/well/lumped.py` | config |
| [`ValveCannotRaisePressureError`](core.md#tango_core.core.errors.ValveCannotRaisePressureError)<br/>an `InvalidPowerStateError` | run | `components/surface/graph.py` | config |
| [`NegativeNetPowerError`](core.md#tango_core.core.errors.NegativeNetPowerError)<br/>an `InvalidPowerStateError` | run | `components/surface/graph.py` | config |
| [`NegativeNetThermalError`](core.md#tango_core.core.errors.NegativeNetThermalError)<br/>an `InvalidPowerStateError` | run | `components/surface/graph.py` | config |
| [`PassivePressureRiseError`](core.md#tango_core.core.errors.PassivePressureRiseError)<br/>an `InvalidPowerStateError` | run | `components/surface/graph.py` | config |
| [`CoolingLimitError`](core.md#tango_core.core.errors.CoolingLimitError) | run | `components/surface/graph.py` | config |
| [`MassRateError`](core.md#tango_core.core.errors.MassRateError) | load | `core/mass_rate.py`, from `workflows/workflow.py` | config |
| [`StaleAccessError`](core.md#tango_core.core.errors.StaleAccessError)<br/>a `LockedStateError` | run | `core/locked_state.py` | bug in a component |
| [`FreshAccessError`](core.md#tango_core.core.errors.FreshAccessError)<br/>a `LockedStateError` | run | `core/locked_state.py` | bug in a component |
| [`DoubleWriteError`](core.md#tango_core.core.errors.DoubleWriteError)<br/>a `LockedStateError` | run | `core/locked_state.py` | bug in a component |

Paths are under `src/tango_core/`. A *config* cause means a different config can avoid the error: a design that does not converge, a pressure that collapses, a plant that consumes more power than it makes. A *bug in a component* means no config should be able to reach it; report it.

`TangoError`, `TESPyError`, and `LockedStateError` are base classes: they are never raised themselves, and catching one catches its whole family. `ComponentSolveError` is defined and exported but has no `raise` site.

## A plant that stops operating

Three run-stage errors can end a plant's operation without ending the run. Two are `NegativeNetPowerError` and `NegativeNetThermalError`, raised when a converged interval's net output is negative: net heat, or net power after every parasitic load (the surface plant's pumps, cooling towers, condensers and downhole pumps). After the first sync interval, when the produced fluid reaching the surface plant is cooler than in the first interval, the plant is shut in instead: `Workflow.run()` returns normally, and `Workflow.shut_in` gives the time, the error and the two temperatures ([One run, end to end](../runtime/one-run.md)). The list is `SHUT_IN_ERRORS` in `orchestrators/system_direct.py`. The third is `SaturationError`, raised while an interval solves when a well's fluid turns two-phase: after the first interval, when the produced fluid of the last accepted interval was cooler than in the first, the plant is shut in at that interval's start (`SHUT_IN_SOLVE_ERRORS`). Cooled CO2, approaching its critical temperature, goes two-phase in the production well before its net power turns negative. In the first interval, or when the fluid has not cooled, all three are raised. Every other error is raised whenever it occurs, including those a cooling plant may meet, such as the rest of the `InvalidPowerStateError` family (a pump that would have to generate power), `WellPressureCollapseError`, `CoolPropError`, `ConvergenceError` and the `TESPyError` family: the error, not a shut-in, is what shows whether cooling, a model limit or a bug caused it.

## Catching errors

```python
from tango_core.core.errors import ConfigError, TangoError
from tango_core.workflows.workflow import Workflow

try:
    workflow = Workflow.from_file("templates/hydro_sf_electric.yml")
    workflow.run()
except ConfigError as exc:
    print(f"The config is invalid: {exc}")
except TangoError as exc:
    print(f"The simulation failed: {exc}")
```

`ConfigError` comes first because it is a `TangoError` too.

Not every failure is a `TangoError`. A few invalid configs raise a plain `ValueError` or `KeyError`, for example an unknown node type in the plant graph, and a bug can raise anything. `tango_core run` ends both with exit code `1` and a traceback.

An optimization treats the run-stage errors with a *config* cause as an infeasible design and keeps searching; `ConfigError` and the `LockedStateError` family stop it. A design whose plant is shut in after its first interval is not infeasible: its LCOE is an annuity over the years it operated. The list is `INFEASIBLE_DESIGN_EXCEPTIONS` in [`pymoo_api`](optimization.md).

How an error collects the component, the step, and the iteration on its way up is described in [Error tracebacks](../ERROR_TRACEBACKS.md).
