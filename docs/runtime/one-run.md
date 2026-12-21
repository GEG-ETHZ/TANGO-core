# One run, end to end

What happens between `tango_core run config.yml` and the results files. The user's two decisions, the config and where the results go (`--save-dir DIR`, or `--no-save` for none; one is required), are the only inputs; the exit code tells a script which stage failed.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#FFFFFF","primaryTextColor":"#202124","primaryBorderColor":"#DADCE0","lineColor":"#5F6368","secondaryColor":"#F8F9FA","tertiaryColor":"#F8F9FA","clusterBkg":"#F8F9FA","clusterBorder":"#DADCE0","edgeLabelBackground":"#FFFFFF"},"flowchart":{"curve":"basis","nodeSpacing":40,"rankSpacing":64,"useMaxWidth":true}} }%%
sequenceDiagram
  autonumber
  actor U as User
  participant CLI as tango_core
  participant WF as Workflow
  participant OR as Orchestrator
  participant C as Components

  U->>CLI: run config.yml
  CLI->>WF: from_file: validate, build
  Note over CLI,WF: ConfigError → exit 1
  CLI->>WF: run()
  WF->>OR: run()
  loop each timestep
    OR->>C: solve(inlet) in order
    C-->>OR: outlet Stream
    OR->>C: check_operable()
    OR->>C: record(t)
  end
  Note over OR,C: output negative after the first timestep, fluid cooled → shut in, stop the loop
  OR->>C: finalize: economics, LCOE
  Note over CLI,C: TangoError → exit 2
  opt --save-dir (not --no-save)
    CLI->>U: write_results(result): .yml, .csv
  end
```

| Step | Code |
|---|---|
| Parse arguments, call `_cmd_run` | `src/tango_core/cli.py` |
| Load and validate, build components and orchestrator | `Workflow.from_file` → `Workflow.__init__` (`src/tango_core/workflows/workflow.py`) |
| Timestep loop | `SystemDirect.run` (`src/tango_core/orchestrators/system_direct.py`) |
| Shut in a plant whose produced fluid has cooled too far | `SystemDirect.run`, `SHUT_IN_ERRORS`, `SHUT_IN_SOLVE_ERRORS` |
| Economics, once | `SystemDirect.finalize` → `DoubletEconomicComponent.solve` (`src/tango_core/components/economic/doublet.py`) |
| Build the result | `Workflow.run` returns a `RunResult` (`src/tango_core/results.py`) |
| Write files | `write_results(result, ...)` (`src/tango_core/results_export.py`), `write_phase_diagrams(result, ...)` (`src/tango_core/phase_diagrams.py`) |

A plant is shut in when a timestep after the first solves but its net
heat, or its net power after every parasitic load, is negative
(`check_operable`; the economic component's check subtracts the cooling
towers, condensers and downhole pumps from the surface plant's net power,
as LCOE does), and the produced fluid
reaching the surface plant is cooler than in the first timestep: the
components go back to the last timestep that worked, the loop stops, and
`Workflow.shut_in` gives the time, the failure, and the produced-fluid
temperature then and in the first timestep. A timestep after the first
that fails because a well's fluid turns two-phase (`SaturationError`), once
the produced fluid of the last timestep that worked is cooler than in the
first, shuts the plant in the same way (`SHUT_IN_SOLVE_ERRORS`). The levelized cost then covers
only the time the plant operated: net power is averaged over it, and CAPEX
is repaid as an annuity over it, with O&M for each year of it. The shut-in
time is the start of the interval whose check failed, so it is known to
within one interval ([Time stepping](time-stepping.md#when-a-plant-is-shut-in)).
Negative output in the first
timestep means the design never worked, and is raised; so is negative
output when the fluid has not cooled. Every other failure is raised in any
timestep, even when cooling may have caused it, such as a pump that would
have to generate power or a fluid state out of range: only an error shows
whether the cause is the plant cooling, a model limit, or a bug.

Exit codes and the files `--save-dir` writes are listed in [Run a simulation](../guides/run.md#3-run-it).
