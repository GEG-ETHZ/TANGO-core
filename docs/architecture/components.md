# The component circuit

![System key: surface plant blue, wells purple, reservoir red, economics teal](../diagrams/system-key.drawio.svg){ align=right width="260" }

A TANGO system is a closed loop of components. Each component's `solve(inlet)` turns an inlet `Stream` (temperature, pressure, mass rate, each held in a `LockedState`) into an outlet `Stream`, which the orchestrator passes to the component named by `next`. Components are solved in `component_idx` order; the loop is cut at the injection well, so the surface plant's outlet feeds the injection well on the next pass. Economics (`components/economic`) is not part of the loop: it runs once after the last timestep and never feeds back into the physics. Each component reports its own costs to it: a well the sections it drills (`drilling_quantities`) and its pump power, the surface plant one item per turbine, pump, cooling tower and heat exchanger (`cost_items`), and the reservoir nothing. See [Economics](../components/economics.md).

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#FFFFFF","primaryTextColor":"#202124","primaryBorderColor":"#DADCE0","lineColor":"#5F6368","secondaryColor":"#F8F9FA","tertiaryColor":"#F8F9FA","clusterBkg":"#F8F9FA","clusterBorder":"#DADCE0","edgeLabelBackground":"#FFFFFF"},"flowchart":{"curve":"basis","nodeSpacing":40,"rankSpacing":64,"useMaxWidth":true}} }%%
flowchart TB
  surf("4 · Surface plant<br/>graph, TESPy")
  inj("0 · Injection well<br/>numerical | lumped")
  res("1 · Reservoir<br/>lumped | gringarten")
  pl("2 · Production well<br/>numerical | lumped")
  pu("3 · Production well + pump<br/>numerical | lumped")
  eco("Economics · doublet<br/>after the last timestep")

  surf -- "Stream, next pass" --> inj
  inj -- "Stream: T · P · ṁ" --> res
  res -- Stream --> pl
  pl -- Stream --> pu
  pu -- Stream --> surf
  pu -. "drilled sections, pump power" .-> eco
  surf -. "equipment cost items" .-> eco

  class inj,pl,pu well
  class res res
  class surf surf
  class eco econ
  classDef well  fill:#F3EDF9,stroke:#7D4FB0,color:#7D4FB0,font-size:15px
  classDef res   fill:#FBEAE7,stroke:#D2402C,color:#D2402C,font-size:15px
  classDef surf  fill:#E8F0FA,stroke:#2F6FBF,color:#2F6FBF,font-size:15px
  classDef econ  fill:#E0F2F1,stroke:#007B83,color:#007B83,font-size:15px
  classDef code  fill:#FFFFFF,stroke:#DADCE0,color:#202124,font-size:15px
  classDef err   fill:#FCE8E6,stroke:#D93025,color:#D93025,font-size:15px
  classDef out   fill:#FFFFFF,stroke:#9AA0A6,color:#5F6368,stroke-dasharray:4 3,font-size:15px
  classDef human fill:#202124,stroke:#9AA0A6,color:#FFFFFF,font-size:15px
```

The circuit above is `templates/hydro_sf_electric.yml`. The four system types reuse the same building blocks:

| System | Example config | Fluid | What differs |
|---|---|---|---|
| Hydrothermal | `hydro_sf_electric.yml`, `hydro_df_electric.yml`, `hydro_ORC_electric.yml` | H₂O | Flash or ORC surface graph |
| EGS | `EGS_electric.yml`, `EGS_direct_heat.yml` | H₂O | Stimulated reservoir as parallel fractures in hot rock (`gringarten`, Gringarten et al. 1975), pumped production well |
| CPG | `CPG_electric.yml` | CO₂ | sCO₂ turbine and condenser, no pump |
| AGS | `AGS_direct_heat.yml` | H₂O | Closed loop with no reservoir: injection well → `horizontal_well` → production well → surface |

Electricity versus direct heat is set by `economic.main_product` and the surface graph.

## System type and slots

A config has no `system_type` key. What makes a config a hydrothermal, EGS, CPG, or AGS system is spread over several choices: which component names the `components:` block holds, the fluid in `common.fluid_name`, the plant graph in `surface.power_plant`, and the reservoir's parameters. Every maintained combination is listed under [Templates](../guides/templates.md).

The component names are fixed, because [linked values](config.md#values-given-once) are found by name. Under another name the relations are not applied: a value the config leaves out stays missing, so the templates no longer load, and a value it gives is not checked against the others.

| Circuit | Component names, in `component_idx` order | Used by |
|---|---|---|
| Doublet | `injection_well`, `reservoir`, `production_well_lower`, `production_well_upper`, `surface` | Hydrothermal, EGS, CPG |
| Closed loop, three wells | `injection_well`, `horizontal_well`, `production_well`, `surface` | AGS |
| Closed loop, one component | a component of `type: grouped_subsurface` (the templates name it `grouped_subsurface`), `surface` | AGS |

In a doublet, `production_well_upper` is a `production_well_with_pump` in the H₂O templates and a plain `production_well` in the CO₂ templates, which have no downhole pump. Every separate well in the templates is `numerical`.

## Registry

`COMPONENT_REGISTRY` (`src/tango_core/components/registry.py`) maps each `(type, variant)` pair of a config to one class.

| `type` | `variant` | Class |
|---|---|---|
| `injection_well` | `lumped`, `numerical` | `LumpedInjectionWell`, `NumericalInjectionWell` |
| `production_well` | `lumped`, `numerical` | `LumpedProductionWell`, `NumericalProductionWell` |
| `production_well_with_pump` | `lumped`, `numerical` | `LumpedProductionWellWithPump`, `NumericalProductionWellWithPump` |
| `horizontal_well` | `numerical` | `NumericalWell` |
| `grouped_subsurface` | `numerical`, `external` | `NumericalGroupedSubsurface`, `ExternalLoopSubsurface` |
| `reservoir` | `lumped`, `gringarten` | `LumpedReservoir` (Adams et al. 2015 depletion fit), `GringartenReservoir` (parallel fractures, Gringarten et al. 1975) |
| `surface` | `graph` | `GraphSurface` |
| `economic` | `doublet` | `DoubletEconomicComponent` |

To add a component, or to cost one, see `src/tango_core/components/AGENTS.md`.
