# Reservoir

<span class="tango-chip reservoir">reservoir</span> `components/reservoir/` · config `type: reservoir`
{ .tango-lede .reservoir }

The reservoir sits between the injection well and the production well. It
turns the injected flow into a pressure drop across the well pattern and
returns the produced temperature, which falls over the years as the rock
cools. Two variants exist: `lumped` and `gringarten`. The well pattern
(doublet, five-spot) comes from `layout.well_pattern`. External reservoir
simulators (CMG, MOOSE, Eclipse, OPM, tNAV) are planned as further variants
of this type.

| Variant | Use it when | Model |
|---|---|---|
| `lumped` | Hydrothermal or CPG aquifers | Closed-form Adams et al. (2015) depletion fit with analytic well-pattern impedance |
| `gringarten` | Enhanced geothermal systems (EGS) with parallel fractures | Gringarten et al. (1975) conductive heat extraction from identical parallel fractures and cubic-law pressure drop (doublet only) |

## How the models work

### Lumped reservoir

::: tango_core.components.reservoir.lumped
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

### Gringarten fractured reservoir

::: tango_core.components.reservoir.gringarten
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

## Config keys

--8<-- "docs/reference/generated/config-reservoir.md"

## Outputs per timestep

Columns in `<name>.smry.csv`, where `<name>` is the component's key in the config.

--8<-- "docs/reference/generated/outputs-reservoir.md"
