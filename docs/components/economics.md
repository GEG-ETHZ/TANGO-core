# Economics

<span class="tango-chip economic">economic</span> `components/economic/` · config `economic: type: doublet`
{ .tango-lede .economic }

Economics is the component configured in the top-level `economic:`
block. It is not part of the fluid loop: it runs once, after the last
timestep, and never feeds back into the physics. Each component in the
loop reports its own costs: the wells the sections they drill and their
downhole pumps, the surface plant its equipment and gathering pipe, and
the reservoir nothing. Economics prices the drilling, adds permitting and
exploration, and computes capital cost (CAPEX), operating cost (OPEX) and
the levelized cost of electricity or heat (LCOE/LCOH). Its results are
the objectives most optimizations minimize.

## What each component reports

| Component | Reports | Priced as |
|---|---|---|
| Wells, `grouped_subsurface` | Each drilled section's role, length, diameter and asset group (`drilling_quantities`); a downhole pump's power | Drilling, one formula per asset group, so a production well split into two components pays one mobilization. The pump's power is a parasitic load |
| Surface plant (`graph`) | One item per turbine, pump (`Compressor`, `PumpOrValve`), cooling tower and heat exchanger, and one for the gathering pipe (`cost_items`) | Equipment CAPEX and cooling-fan parasitic power |
| Reservoir | Nothing | — |

A `PumpOrValve` is priced as a pump even on steps where it acts as a
valve, on the larger of its running power and the power it needs to
start the flow (`startup_pump_sizing`). Heat exchangers cost nothing until
the `hx_*` prices are set. Equipment is sized on its peak load over the
run (`sizing_basis: peak`, the default): the largest power or heat duty
each turbine, pump, cooling tower and heat exchanger meets, since it has to
handle it, however briefly. `sizing_basis: average` sizes it on its
time-weighted mean instead. The electricity pumps and fans draw, and the
plant's output, are energy, so they are averaged either way. With fine
early steps a short spike (an AGS loop's first weeks, for example) sets the
size; capping it is #55's open question. The formulas and their sources are in the
code's docstrings and in [Sources](../SOURCES.md).

## How the model works

::: tango_core.components.economic.doublet
    options:
      members: false
      show_root_heading: false
      show_root_toc_entry: false

## Config keys

--8<-- "docs/reference/generated/config-economic.md"

## Results

One row in `<name>.econ.csv`, written when the config has an `economic:` block.

--8<-- "docs/reference/generated/outputs-economic.md"
