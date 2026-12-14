# Optimization

An optimization searches the design space of one config for the best
trade-off between objectives, for example the lowest LCOE against the
highest net power. TANGO runs a full simulation for every candidate design,
so an optimization is many ordinary runs steered by a genetic algorithm
(NSGA-II, from [pymoo](https://pymoo.org)), implemented in `pymoo_api`.
Ready-made apps include `applications/opt_hydro_sf_electric`,
`opt_hydro_df_electric`, and `opt_AGS_direct_heat`.

To start, copy the closest app (`uv run tango_core init . --app <name>`)
and change its parameters and objectives. Run it small first: a tiny
`--n-max-gen` and `--pop-size` with a throwaway `--save-dir`.

## The three building blocks

A **parameter** (`ParamSpec`) is one decision variable: a name, bounds,
and a function that writes the value into a copy of the config. Each
candidate is a fresh config, never a modified live object.

```python
--8<-- "applications/opt_hydro_sf_electric/opt_hydro_sf_electric.py:param"
```

An **objective** (`ObjectiveSpec`) reads one number from a finished run;
every objective is minimized, so a quantity to maximize is negated.
Constraints (`ConstraintSpec`) work the same way and mark a design
infeasible instead of ranking it.

```python
--8<-- "applications/opt_hydro_sf_electric/opt_hydro_sf_electric.py:objective"
```

**`Minimization`** ties them to a base workflow and runs the search, in
parallel when `n_processes` is above one. A run that fails to converge or
breaks a physical limit counts as infeasible instead of stopping the search.
A plant whose net output turns negative, or whose well's fluid turns
two-phase, after its first timestep because its produced fluid has cooled
is shut in instead
([One run, end to end](../runtime/one-run.md)), and its LCOE is an annuity
over the years it operated; any other failure, in any timestep, makes the design
infeasible. An app's mean-power objective is the economics' `net_power_W` or
`net_thermal_W`, the output the LCOE divides by, averaged over the same
years: a design that is shut in early is penalized through its LCOE alone,
not by averaging zero output into its mean power.

```python
--8<-- "src/tango_core/pymoo_api.py:minimization"
```

The examples above are included from `applications/opt_hydro_sf_electric/opt_hydro_sf_electric.py` and from `OptApp.run_optimization` in `src/tango_core/pymoo_api.py`, so they always match the code.

## Searching the shape of the mass rate

An opt app can take its mass-rate decision variables from its template's `sim_config.mass_rate` (see [Time stepping](../runtime/time-stepping.md#a-mass-rate-that-changes-over-the-run)), so the shape searched is set in the YAML, not in the app:

| Template's `mass_rate` | Decision variables | Bounds |
|---|---|---|
| a number | `mass_rate_kg_per_s` | the app's flow bounds |
| a schedule | `mass_rate_<years>y_kg_per_s`, one per listed time | the app's flow bounds, for each |
| a polynomial | `mass_rate_c<k>_kg_per_s`, one per coefficient | `c0`: the flow bounds; each higher one: plus or minus their span |

The template's values are the design point the baseline and `--smoke` runs use; the search varies them. A schedule keeps every design within the flow bounds at every time, since the rate is linear between the times. A polynomial can leave them between its ends: above the upper bound, the run decides whether it works; at zero or below, the design is infeasible (`MassRateError`).

`opt_hydro_sf_electric` does this (`_flow_params`): its template gives a schedule at years 0, 5, 10, 15 and 20. To search different times, or a polynomial, change `templates/hydro_sf_electric.yml`; DVC then reruns the search, since the template is one of its dependencies. More variables may need a larger `pop_size` or more generations.

## Stopping and restarting

An optimization can run for hours, so what survives an interruption matters.

| Question | Answer |
|---|---|
| What is on disk while it runs? | With the default settings, the current front is written after every generation to `pareto_results_partial.csv` and `pareto_configs_partial/` in the save directory. The final `pareto_results.csv` is written only when the search ends. |
| What happens on Ctrl-C, a kill, or a job time limit? | The process ends. `pymoo_api` installs no signal handler, so the generation in progress is lost and the partial files hold the last completed one. |
| Can a stopped search resume? | No. `seed_from` (`--seed-from` in an app) starts a new search whose first population comes from a saved front. It begins at generation 1, so it does not retrace the stopped search. |
| What does `--clean` do to a stopped search? | It empties the save directory, the partial files included. Copy `pareto_results_partial.csv` elsewhere before a rerun with `--clean`, then pass the copy to `--seed-from`. |
| Is the search seeded? | Yes. `PymooConfig.seed` defaults to `1` and is passed to pymoo; `seed=None` (`--no-seed`) draws a new seed for each search. |
| How are the worker processes started? | `n_processes` above one opens a `multiprocessing.Pool` with Python's default start method for the platform: spawn on macOS and Windows, fork on Linux for the supported Python versions. |

## How the optimization works

::: tango_core.pymoo_api
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

Every class and option: [API reference](../reference/optimization.md).
