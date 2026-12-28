# `tango_core.components`

`components` is where the physics and the money live. Each physical part of a geothermal system (an injection well, the reservoir, a production well, the surface plant) is one class here. So is the economics that prices them. The config picks the parts. This package makes them interchangeable: any well can sit in any circuit, as long as it speaks the same interface.

## The ideas you need

**What a component must do.** Subclass the base for its kind (`WellComponent`, `ReservoirComponent`, `SurfaceComponent` or `EconomicComponent`). Then implement `solve(inlet, step)`: read the inlet `Stream` and write `self.outlet` and `self.state`. The base classes hold the fields every component of that kind shares. One example is `injection_pressure` on the surface plant, which `SystemBCIteration` updates on each pass for `grouped_subsurface` circuits.

**Inlet and outlet are `Stream`s.** A component never calls its neighbor. It sees one inlet `Stream` (T, P, ṁ) and produces one outlet `Stream`. The orchestrator wires each outlet to the component named by `next`.

**State and history.** Values that change during a run live in a `*State` dataclass, each one a `LockedState`. Every `*State` field has a `list` twin in a `*History` class that is appended after each timestep. `LumpedReservoirState` and `LumpedReservoirHistory` in `reservoir/lumped.py` are the simplest pair to read.

**The registry.** `registry.py` maps each YAML `(type, variant)` pair to a class. One example is `("production_well_with_pump", "numerical")` → `NumericalProductionWellWithPump`. A new class appears in configs only after it gets an entry here.

**Each component reports its own costs.** A component's costs live next to its physics. After the last timestep, `DoubletEconomicComponent` asks every component for:

- `cost_items(basis, context)`: one `CostItem` per piece of equipment, with its capital cost, its O&M basis and the parasitic power it draws. The surface plant reports its turbines, pumps, cooling towers, heat exchangers and gathering pipe; a well with a pump reports the pump's power;
- `drilling_quantities()`: the sections a well drills, priced per asset group, so a production well split into two components pays one mobilization;
- `startup_friction_loss_Pa()` and `starts_flow()`: what a pump must overcome to start a thermosiphon's flow, which sizes its startup pump.

The base class raises `NotImplementedError` for the first three, so a new component is never costed at 0 by omission. The reservoir reports nothing. The economic component prices the drilling, adds permitting and exploration, and computes OPEX and LCOE from the surface's `net_output`. Heat exchangers are costed at 0 until the economic config's `hx_*` prices are set, so a pure direct-heat plant still reports a surface-plant CAPEX of 0. To cost a new component, see [`components/AGENTS.md`](https://github.com/GEG-ETHZ/TANGO-core/blob/main/src/tango_core/components/AGENTS.md).

External simulators (RAFT, CMG, MOOSE, and others) enter as component implementations; `grouped_subsurface` `variant: raft` (`RaftGroupedSubsurface`, backed by `external/raft_wrapper.py`) couples RAFT today.

## Read these first

1. `reservoir/lumped.py`, `LumpedReservoir`: a complete component in one file; start with its `solve`.
2. `well/numerical.py`, `NumericalWell`: a marched well. `_march` is one explicit pass over the cells.
3. `surface/graph.py`, `GraphSurface`: the plant as a TESPy network built from the config's `power_plant` nodes and edges.
4. `economic/doublet.py`, `DoubletEconomicComponent.solve`, and `GraphSurface.cost_items` in `surface/graph.py`: how costs are reported and combined.

## Reference

| Subpackage | Base class | Implementations |
|---|---|---|
| `well/` | `WellComponent` (`base.py`) | `lumped.py`: `LumpedInjectionWell`, `LumpedProductionWell`, `LumpedProductionWellWithPump`. `numerical.py`: `NumericalWell`, `NumericalInjectionWell`, `NumericalProductionWell`, `NumericalProductionWellWithPump`. `grouped_subsurface.py`: `NumericalGroupedSubsurface`, `RaftGroupedSubsurface` |
| `reservoir/` | `ReservoirComponent` (`base.py`) | `lumped.py`: `LumpedReservoir`. `gringarten.py`: `GringartenReservoir`, heat extraction from parallel fractures (EGS). `wellpattern_impedance.py`: `WellPattern` |
| `surface/` | `SurfaceComponent` (`base.py`) | `graph.py`: `GraphSurface` |
| `economic/` | `EconomicComponent` (`base.py`) | `doublet.py`: `DoubletEconomicComponent` |
| `registry.py` | — | `COMPONENT_REGISTRY` |

To add a component, follow [`components/AGENTS.md`](https://github.com/GEG-ETHZ/TANGO-core/blob/main/src/tango_core/components/AGENTS.md).
