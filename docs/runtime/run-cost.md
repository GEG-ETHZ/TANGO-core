# What a run costs

This page says how long one `tango_core run` takes, how much memory it needs, and where the time goes. Use it to size a sweep or an optimization, where the cost of one run is multiplied by thousands.

One run of a template took 1.2 to 3.2 seconds on the laptop named below and needed about 300 MB of memory. The solve is often the smaller part: starting Python and building the components took 0.5 to 0.6 seconds for every config, and writing the results, mostly the phase diagrams, took at least 0.4 seconds.

| Stage | What happens | Wall time | Code |
|---|---|---|---|
| Start and build | Start Python, import `tango_core`, load and validate the config, build the components | 0.5 to 0.6 s | `Workflow.from_file` |
| Solve | Every step of the project's life, then the economics | 0.1 to 1.8 s | `Workflow.run` |
| Write | The three data files, and one phase diagram of about 5 MB per fluid | 0.4 to 1.1 s | `write_results`, `write_phase_diagrams` |
| Whole run | `tango_core run <config> --save-dir DIR` | 1.2 to 3.2 s | `src/tango_core/cli.py` |

Each range is over the medians of three runs per template, each run in its own process. Start and build, solve, and peak memory (220 to 310 MB) cover the 18 templates that run without RAFT. Write and whole run cover 17 of them: `AGS_ORC_electric_grouped_subsurface.yml` was not timed with its phase diagrams.

| Template | Start and build | Solve | Write | Whole run |
|---|---|---|---|---|
| `CPG_direct_heat.yml`, the fastest | 0.58 s | 0.14 s | 0.47 s | 1.19 s |
| `hydro_sf_electric.yml` | 0.59 s | 0.60 s | 0.55 s | 1.74 s |
| `hydro_ORC_electric.yml` | 0.56 s | 0.97 s | 0.58 s | 2.11 s |
| `hydro_sf_electric_5spot.yml`, the slowest | 0.57 s | 1.51 s | 1.14 s | 3.22 s |

Measured on TANGO 1.2.0 at commit `b8280fc0`, on macOS 26.6 (Apple M5 Max), Python 3.13, on 2026-12-03, with `/usr/bin/time -l`. The first run after an install is several times slower, because Python compiles the package once. Another machine gives other numbers.

## What follows from it

1. **Skip the files you do not read.** `--no-save` leaves out the write stage. In Python, `Workflow(config).run()` writes no result files (a RAFT subsurface writes its own into a temporary directory, deleted when the process exits); an optimization reads its objectives from the solved object.
2. **Keep the process for many runs.** A process that runs many configs one after the other pays the start once. Whether that is safe is covered in [Reproducibility](reproducibility.md).
3. **More numeric threads do not help.** The solve took the same time with the numeric libraries limited to one thread and to four (`OMP_NUM_THREADS` and its siblings), on the three templates checked. To use several cores, run several processes, as `PymooConfig.n_processes` does.
4. **Look inside the solve with the loop levels.** Which loop repeats how often is described in [How a run iterates](index.md).

## Measure it yourself

```bash
# start and build
/usr/bin/time -l uv run tango_core validate templates/hydro_sf_electric.yml
# plus the solve
/usr/bin/time -l uv run tango_core run templates/hydro_sf_electric.yml --no-save
# plus the write
/usr/bin/time -l uv run tango_core run templates/hydro_sf_electric.yml --save-dir results/
```

`tango_core run` prints the solve time itself, as `Elapsed time`. On Linux, use `/usr/bin/time -v`.
