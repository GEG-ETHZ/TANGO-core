# Time stepping

How a run steps through time: where the steps come from, how subsystems on different grids pass streams to each other, what each component does with a step, and how results over steps of different lengths are combined. All times are in seconds since the start of operation.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#FFFFFF","primaryTextColor":"#202124","primaryBorderColor":"#DADCE0","lineColor":"#5F6368","secondaryColor":"#F8F9FA","tertiaryColor":"#F8F9FA","clusterBkg":"#F8F9FA","clusterBorder":"#DADCE0","edgeLabelBackground":"#FFFFFF"},"flowchart":{"curve":"basis","nodeSpacing":40,"rankSpacing":64,"useMaxWidth":true}} }%%
flowchart TB
  cfg["sim_config: shorthand or time_stepping"]:::human
  steps["TimeStepping.intervals(): each subsystem's TimeSteps per sync interval"]:::code
  solve["component.solve(inlet, step): advance by step.dt"]:::code
  sync["sync_stream: a stream into another subsystem, by its SyncRule"]:::code
  rec["record(interval): sizing every step; history + time_history every save_interval"]:::code
  econ["economics: each component's time-weighted means, from sizing"]:::econ
  cfg --> steps --> solve --> rec --> econ
  solve --> sync --> solve
  classDef code  fill:#FFFFFF,stroke:#DADCE0,color:#202124,font-size:15px
  classDef econ  fill:#E0F2F1,stroke:#007B83,color:#007B83,font-size:15px
  classDef human fill:#202124,stroke:#9AA0A6,color:#FFFFFF,font-size:15px
```

## Giving the steps

A config gives its steps one of two ways, never both:

```yaml
sim_config:
  # The shorthand: one fixed grid shared by every component.
  num_tsteps: 25
  dt_years: 1.0

  # ...or a time_stepping block:
  time_stepping:
    subsystems:
      all:
        components: [injection_well, reservoir, production_well, surface]
        grid: {scheme: times, times: [8.64e4, 6.048e5, 2.628e6, 3.1536e7, 7.884e8]}
```

`dt_years` is the one time input not in seconds; it is converted once, when the shorthand becomes a single subsystem, `all`, on one fixed grid. A subsystem names a contiguous run of circuit components that step together on one grid. Every component must be in exactly one subsystem, and every subsystem's grid must end at the same time, which is the project lifetime.

| `scheme` | Fields | Steps |
|---|---|---|
| `fixed` | `step` (s), `num_steps` | `num_steps` even steps of `step`; 20 one-year steps are `{scheme: fixed, step: 3.1536e7, num_steps: 20}` |
| `times` | `times` (s) | One step ending at each listed time, the first starting at 0; strictly increasing, the last one is the end |

With a single subsystem, the `fixed` scheme and the shorthand give the same grid; the shorthand is the shorter way to write it. `fixed` is there for runs with several subsystems, where each subsystem can have fixed steps of its own length, for example 6-month steps for the subsurface and 1-year steps for the surface plant.

Which grid fits depends on the case: an even grid for slow, steady behavior, or a list of times that is fine where things change fast (for example the first weeks of an AGS loop) and coarse afterwards.

## Several subsystems

Subsystems let parts of the circuit take steps of different lengths, for example a closed loop's wells on 6-month steps and the surface plant on 1-year steps:

```yaml
sim_config:
  time_stepping:
    subsystems:
      subsurface:
        components: [injection_well, horizontal_well, production_well]
        grid: {scheme: fixed, step: 1.5768e7, num_steps: 50}    # 6-month steps
      surface:
        components: [surface]
        grid: {scheme: fixed, step: 3.1536e7, num_steps: 25}    # 1-year steps
    sync:                                   # optional; these are the defaults
      subsurface -> surface: period_average
```

The times at which every grid has a step end are the **sync times**, and the span between two of them is a **sync interval** (`TimeStepping.intervals()`). Above, every year is one interval, in which the wells take two steps and the surface plant one. With a single subsystem, every step is its own interval. Grids that share no step end but the last make the whole run one interval.

Each interval is solved in circuit order, one subsystem at a time, each through all its own steps in the interval. A stream passing into another subsystem is collected over the sender's steps, then converted to each of the receiver's steps by the edge's sync rule (`sync_stream`):

| Rule | Each receiving step gets |
|---|---|
| `hold` | The value of the sending step that covers the receiving step's start |
| `period_average` | The average of the sent values over the receiving step, each weighted by its overlap |

An edge without a `sync` entry uses `hold` when the receiver's grid has more steps than the sender's, and `period_average` otherwise. When one sent value covers a receiving step, both rules pass it on unchanged, so two subsystems on the same grid give exactly the run of one subsystem on that grid.

The stream that wraps around the circuit, from the last subsystem back to the first, is solved differently by the two orchestrators:

- `SystemBCIteration` (with `injection_mode`) converges the injection enthalpy once per interval: every pass solves all subsystems through the whole interval, the circuit entry holds one injection stream over its steps, and the loop converges it to the surface plant's outlet enthalpy averaged over the interval. A `sync` rule for the edge into the circuit entry is rejected.
- `SystemDirect` passes the wrapped stream on to the next interval, the same one-pass lag as between two steps of a single subsystem.

Two more rules are checked when the workflow is built:

- A subsystem must be a contiguous run of `component_idx`, so the circuit passes through it once per step.
- A component whose state partly lives in an external simulator (RAFT) can take only one step per interval, because that simulator commits a step only once the interval has converged.

## A mass rate that changes over the run

`sim_config.mass_rate` is one number for the whole run, a schedule, or a polynomial. A schedule gives rates at given times (in seconds), linear between them and held flat before the first time and after the last:

```yaml
sim_config:
  mass_rate:
    scheme: schedule
    times: [0, 63_072_000, 630_720_000]   # 0, 2 and 20 years
    values: [40.0, 60.0, 60.0]            # kg/s
```

The circuit carries one rate per sync interval: the schedule's time average over that interval. So with yearly steps, a ramp from 40 to 60 kg/s over the first two years runs at 45 kg/s in the first year and 55 kg/s in the second, and the mass circulated over the run is the schedule's whatever the grid. To follow a schedule more closely, use shorter steps where it changes. `mass_rate: 147.0` is shorthand for `{scheme: constant, value: 147.0}`.

A polynomial gives a smooth rate with a few coefficients, in time normalized by a `duration`:

```yaml
sim_config:
  mass_rate:
    scheme: polynomial
    coefficients: [40.0, 20.0]   # kg/s: 40 + 20 τ, τ = t / duration
    duration: 63_072_000         # s, 2 years; the rate holds at 60 kg/s after it
```

The rate is `Σ c_k τ^k` with `τ = t / duration` up to `duration`, and its value at `duration` after it. Every coefficient is in kg/s: `c0` is the starting rate, and `c_k` the size of the k-th term at `duration`. This example runs the same as the schedule's ramp above, and each interval again runs at the polynomial's exact average over it.

The rate must be positive over the whole run. A schedule's values are checked when the config is read. A polynomial can dip to zero or below between its ends, so the workflow finds its lowest rate over the run exactly (at an end, or where its derivative is zero) and raises `MassRateError` before running if that is not positive. An optimizer counts this as an infeasible design and keeps searching.

A component whose model holds only for a constant rate (`requires_constant_mass_rate`) refuses a schedule or polynomial whose rate changes, with a `ConfigError`.

An opt app can search the shape of the rate; see [Optimization](../guides/optimization.md#searching-the-shape-of-the-mass-rate).

## What a step does

Each `TimeStep` carries `t_start` and `dt`, its length. The orchestrator passes it to every `solve(inlet, step)`. Components with memory across steps advance by `step.dt`: a numerical well's dimensionless time, the lumped reservoir's extracted energy, the Gringarten reservoir's record of past injection temperatures, and RAFT's clock. No component stores a step length of its own.

After an interval is accepted, every component records each of its steps in it: it appends its state to its history and the step to its `time_history`, so entry `i` of every history list belongs to step `i` of `time_history`, also under `save_interval` thinning. A component that took several steps in the interval keeps a copy of its state after each earlier step (`hold_step_record`), since later steps and later passes overwrite `state`; the copies from the accepted pass are recorded in order. Components on different grids therefore have histories of different lengths, each with its own time axis.

## When a plant is shut in

A plant whose produced fluid has cooled until its net output turns negative is shut in ([One run, end to end](one-run.md)). The grid sets how precisely that time is known:

- The check runs once per sync interval, after the interval has converged, on each component's state at its last step in the interval. The earlier steps a subsystem takes within the interval are not checked.
- When the check fails, or an interval fails to solve because a well's fluid turns two-phase, the whole interval is dropped: the shut-in time (`Workflow.shut_in.time`, the economics' `shut_in_time`) is the interval's start, and the plant is counted as operating up to there.

So the time the plant operated is understated by up to one sync interval: with yearly steps, by up to a year, for a plant whose output turns negative just before the end of an interval. The LCOE leaves that interval out: its annuity is over the shorter time, and its average power omits the interval's output. On a single grid each step is an interval; with several subsystems the interval is the span between sync times, which can be much longer than any one step. Grids that share no step end but the last make the whole run one interval, and negative output is then always raised, as in a first interval. To place a shut-in more precisely, use shorter steps where it is expected, for example with a `times` grid that refines the later years.

## Combining steps

Run averages weight each step's value by the length of its own step, so a short early step does not count as much as a long late one. They come from each component's `sizing` accumulators (`SizingAccumulators` in `src/tango_core/core/costs.py`), which every accepted step updates whatever the component's `save_interval`, and a step the convergence loop solves again counts once. This covers net electric and thermal power, the node duties used for plant CAPEX, and downhole pump power, and with them LCOE and the opt apps' mean-power objectives. On an evenly spaced grid the mean is computed as a plain mean, exactly as `time_weighted_mean` (`src/tango_core/core/time_stepping.py`) computes it over a recorded history. The project lifetime in the discounting is the time at which the grids end: the last `times` entry, `num_steps` steps of `step`, or `num_tsteps` steps of `dt_years`.

The per-step results CSV (`<stem>.smry.csv`) has one row per step end time, `time [s]`; each component's values sit in the rows of its own step ends, and a component with no step ending at a row's time leaves that cell empty. The phase-diagram slider follows the surface plant's steps, and shows each other component at the step that covers the surface step's end time.
