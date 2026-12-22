# Grouped subsurface

<span class="tango-chip well">well</span> `components/well/grouped_subsurface.py` · config `type: grouped_subsurface`
{ .tango-lede .well }

An AGS loop's whole subsurface (injection well, horizontal well and
production well) as one circuit component, so the same config shape can be
simulated by different models: tango's own numerical wells, or a
subsurface-loop module, a model in its own package that also models the
surrounding rock.

Both variants set the loop's mass flow and temperature at the injection
wellhead and its pressure at the production wellhead
(`sim_config.target_extraction_pressure`), and solve for the injection
pressure, which the surface plant then delivers. The configured surface
`injection_pressure` is only the first timestep's starting guess. Why, and
how the numerical variant does it, is under "Boundary conditions" below.

| Variant | Use it when | Model |
|---|---|---|
| `numerical` | The standard AGS loop with tango's own wells | Three numerical wells marched in sequence, from the injection pressure that delivers the production pressure (found by shooting; the same physics as three separate well components, solved the other way round) |
| `external` | The rock's heat exchange should come from a model of its own, such as URSON's 3D finite elements | A subsurface-loop module (`module: <name>`) simulates the wells and the rock from its `template`; the modules file (`--modules`) says how it runs. TANGO-core ships no module; the URSON module comes from URSON's repository ([Install](../guides/install.md#optional-a-subsurface-loop-module)) |

Example: `templates/AGS_ORC_electric_grouped_subsurface.yml` (`numerical`). An example
of the `external` variant comes with the URSON module, in URSON's repository.

## How the models work

### The grouped loop

::: tango_core.components.well.grouped_subsurface
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

### How a module runs: the modules file

::: tango_core.external.modules_file
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

### Reaching a loop module

::: tango_core.external.loop_connection
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

## Config keys

--8<-- "docs/reference/generated/config-grouped_subsurface.md"

## Outputs per timestep

Columns in `<name>.smry.csv`, where `<name>` is the component's key in the config.
The model's profile along the well is a list per timestep, so it is in
`<stem>.results.yml`, not the CSV.

With `--save-dir`, a module that runs in tango's process also keeps its own
output files in `<stem>.<output_name>/` (see `tango_core.results_export`).
A module on a server keeps them there.

--8<-- "docs/reference/generated/outputs-grouped_subsurface.md"
