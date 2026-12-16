# Grouped subsurface

<span class="tango-chip well">well</span> `components/well/grouped_subsurface.py` · config `type: grouped_subsurface`
{ .tango-lede .well }

An AGS loop's whole subsurface (injection well, horizontal well and
production well) as one circuit component, so the same config shape can be
simulated by different models: tango's own numerical wells, or RAFT, which
also models the surrounding rock, or a trained surrogate of RAFT.

All variants set the loop's mass flow and temperature at the injection
wellhead and its pressure at the production wellhead
(`sim_config.target_extraction_pressure`), and solve for the injection
pressure, which the surface plant then delivers. The configured surface
`injection_pressure` is only the first timestep's starting guess. Why, and
how the numerical variant does it, is under "Boundary conditions" below.

![The RAFT template's loop and ORC plant. Purple ① and ② mark where tango and RAFT exchange boundary conditions each pass; the grey box shows how each timestep's passes converge.](../diagrams/AGS_ORC_electric_raft_topology.svg)

| Variant | Use it when | Model |
|---|---|---|
| `numerical` | The standard AGS loop with tango's own wells | Three numerical wells marched in sequence, from the injection pressure that delivers the production pressure (found by shooting; the same physics as three separate well components, solved the other way round) |
| `raft` | The rock's heat exchange should come from a 3D finite-element model | RAFT simulates the wells and the rock; needs the optional RAFT install ([Install](../guides/install.md#optional-raft-subsurface-simulator)) |
| `raft_surrogate` | The same loop as `raft`, in milliseconds, inside the surrogate's trained domain | A trained surrogate of RAFT's closed-loop AGS model replaces RAFT; needs the optional surrogate install ([Install](../guides/install.md#optional-raft-surrogate)) |

Example: `templates/AGS_ORC_electric_grouped_subsurface.yml` (`numerical`) and
`templates/AGS_ORC_electric_raft.yml` (`raft`) and
`templates/AGS_ORC_electric_surrogate.yml` (`raft_surrogate`), the same site and plant.

To switch a RAFT config to the surrogate, change `variant: raft` to `variant:
raft_surrogate` and the `raft:` block (`template`) to a `raft_surrogate:` block (`model`,
the surrogate's folder); no other setting changes. The surrogate is valid only
inside the domain it was trained on, and **a case outside it is an error, never
a warning or a quiet extrapolation**: `ConfigError` for the site (rock
properties, thermal gradient, surface temperature, well depth, lateral length,
diameter, roughness), `ComponentSolveError` for a step length (one year) or step
count (30) outside it, and for a mass rate, injection temperature or production
pressure outside it that is still there when the step converges (an iteration
may pass through such values on its way, as tango's first guess of the surface
temperature, 290 K, is below the trained 293 K; the surrogate then evaluates
the trial at the range's edge and refuses to accept it). The ranges are
in the folder's `surrogate.json` (`domain`). Use `raft` for anything outside.

## How the models work

### The grouped loop

::: tango_core.components.well.grouped_subsurface
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

### RAFT coupling

::: tango_core.external.raft_wrapper
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

### Surrogate coupling

::: tango_core.external.surrogate_wrapper
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

## Config keys

--8<-- "docs/reference/generated/config-grouped_subsurface.md"

## Outputs per timestep

Columns in `<name>.smry.csv`, where `<name>` is the component's key in the config.
With the `raft_surrogate` variant, the model's own columns are `<name>.raft_surrogate.*` in
place of `<name>.raft.*`, with the same fields; it has no internal steps (one per
timestep), and it keeps no output files of its own (no VTKs). Its profile along
the well (pressure, temperature, Reynolds number and heat transfer coefficient, on
RAFT's 123 nodes and 122 elements) is the surrogate's own prediction, and the phase
diagram draws the loop's three segments from it as for RAFT.
RAFT's step sizes and its profile along the well are lists per timestep, so
they are in `<stem>.results.yml`, not the CSV.

With `--save-dir`, RAFT also keeps its own output in `<stem>.raft/`: the
matrix and well VTKs (at the template's `output_vtk` and `output_frequency`,
once per tango timestep, plus the initial state) and its flow log. Without
`--save-dir`, RAFT writes no VTKs and keeps nothing.

--8<-- "docs/reference/generated/outputs-grouped_subsurface.md"
