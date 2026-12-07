# Proposal

## Why

All costing happens in one place, `DoubletEconomicComponent` (`components/economic/doublet.py`), which runs once after the last step and reads other components' internals: `GraphSurface`'s TESPy node configs (`type`, `Subtype`, `set_number`, `design`, `cooling_tower_mode`) and node history, and the wells through `well_sections()`. Every new kind of component, or new cost, has to be taught to that one class (#17):

- A surface that is not a TESPy network gets a plant CAPEX of 0 with no error. The reversible ORC / heat-pump coupling (`add-revorc-coupling`) is the first such surface, and it needs its plant costed per module.
- Costs waiting on this structure: stimulation and re-stimulation (#93, which needs a periodic cost), startup pumps (#84), makeup working fluid (#62), every turbine with its fluid factor (#99), multi-segment well CAPEX (`docs/tango_tasks.md`).
- Sizing equipment on something other than the run average (#78, #55), and costing two products (#96), are questions about how each component's costs are sized and combined, which the current single reader makes hard to answer per component.

The roadmap (`docs/TANGO_vision_and_roadmap/README.md`, "Object-oriented per-component economics") recorded the decision to keep the central component for now, while narrower fixes landed. FlexGEO's integrated modelling framework (task T4.5) now needs more than one kind of component costed, so this change revisits that decision for the part that is needed: components report their own costs; financing stays central. The components on the way:

- The RevORC surface (`add-revorc-coupling`), for MS4.2 (all partner models coupled by the end of January 2027). It is costed per module, from a CAPEX and a fixed O&M per module that its authors will provide (agreed 2026-11-20), so it is also the first item with an O&M of its own rather than a fraction of CAPEX.
- External models wrapped through the shared wrapper base (#162, `add-external-model-integration`, whose design already assumes the component reports its own costs): RAFT today, then storage (HT-ATES through GOLEM, borehole storage), and CLG-SAM once it moves into TANGO-core.
- Grouped subsystems with their own inner graph (#133), whose cost is the cost of their parts.

## What Changes

- Every flow component reports its own cost items through one method, `cost_items(basis)`, returning a list of `CostItem`s (name, category, CAPEX, fixed annual O&M, parasitic power). A component with no costs returns an empty list explicitly; the base class raises `NotImplementedError`, so no component is costed as zero by omission.
- Move each existing cost formula, unchanged, into the component that owns the equipment: drilling quantities into the wells and grouped subsurface; turbine, pump, cooler and condenser costs and the cooling parasitic power into `GraphSurface`; the surface pipe into the surface.
- Drilling is reported as quantities (length, diameter, role, asset group) and priced per asset group by one drilling cost model, because the cost is nonlinear in total length and split wells (`production_well_lower`/`upper`) are drilled as one.
- The economic component keeps project-level costs (permitting, exploration), financing (CRF, O&M fraction, capacity factor), `MainProduct` and the levelized costs, and sums what the components report.
- Each component sizes its costs on its own time grid (#150), so components on different grids need no common resampling. Sizing quantities accumulate on every accepted step, so `save_interval` no longer changes costs (design D13).
- Surfaces report net electric and thermal output through an abstract method instead of fields read by duck typing (design D3a).
- Each item names its O&M basis with a `StrEnum`, `OmBasis`: a fraction of its CAPEX (today's rule) or its own fixed O&M, never both (design D10). Every item today uses the fraction, so O&M is unchanged.
- The economic component receives the components and the project lifetime as arguments to `solve`, instead of the orchestrator and `Workflow` setting its private attributes (`_components`, `_lifetime`).
- Add unit tests that pin every cost formula before it moves.
- **No change in results from the refactor**: every template's LCOE golden, every `EconomicState` field and the `.econ.csv` output stay the same.
- Fix the cost gaps found while mapping the code (design D7):
  - costing `PumpOrValve` as a pump sized for thermosiphon startup (D12; this is the only fix that changes goldens);
  - heat-exchanger cost items, zero by default (D14);
  - a `ConfigError` for CO2 with an open cooling tower (D15).

  Each fix is its own commit, after the refactor (D17).

### Non-goals

- The water-only cost factors for turbines and pumps (F25, #99) and verifying the cost formulas' primary sources (F29). They are recorded in `.agent/FINDINGS.md`.
- Sizing on anything other than the run average (#78, #55). The interface takes a sizing basis so those changes have one place to add it.
- Periodic, scheduled or use-based costs and a year-by-year cash flow: re-stimulation (#93), injected water (#90, flexgeo#39), makeup working fluid (#62), and a year-by-year investment path such as the multi-year dispatch model's. Each cost will be discounted in its own year (design D8); because that also changes how energy is discounted, and so every LCOE, it is its own change.
- Costing two products (#96). The RevORC plant delivers heat and power in alternating modes, so FlexGEO will need it, but it changes how costs are divided, not how they are reported.
- New cost items (#62, #84, #93), and the RevORC plant's own items, which come with `add-revorc-coupling`.

## Capabilities

### New Capabilities

- `component-costs`: each component reporting its own cost items, and the economic component combining them with project-level costs into CAPEX, O&M and levelized cost.

### Modified Capabilities

None. No specs exist yet in `openspec/specs/`.

## Impact

- `core/`: `CostItem`, `CostCategory` (`StrEnum`), `SizingBasis` (`StrEnum`, `AVERAGE` only for now), `DrillingQuantity`; `FlowComponent.cost_items` raising `NotImplementedError`.
- `components/well/`, `grouped_subsurface.py`: drilling quantities, replacing `well_sections()`, `WellSection` and `HasWellSections` (design open question 3).
- `components/surface/graph.py` and a new `components/surface/plant_costs.py`: plant cost items and cooling parasitic power, taking over `_compute_surface_plant_capex`, the cooler and condenser code and the BAC coefficients from `doublet.py`.
- `components/reservoir/`: explicit empty cost list.
- `components/economic/`: `doublet.py` reduced to project-level costs, drilling pricing, financing and levelized cost; `base.py` `solve(components, lifetime)`.
- `orchestrators/system_direct.py` `finalize()`, `workflows/workflow.py`: pass components and lifetime instead of setting private attributes.
- New unit tests per cost formula. `tests/regtest/test_templates.py` goldens are unchanged until the `PumpOrValve` fix (D12), whose two commits update the goldens of the templates with a `PumpOrValve`, from checked runs.
- `core/component.py`: sizing accumulators (D13). `components/well/numerical.py`, `grouped_subsurface.py`: a `delta_p_friction` history (D12).
- `docs/components/economics.md`, `docs/architecture/components.md`, `src/tango_core/README.md` ("costing each component inside the component itself is not implemented"), `src/tango_core/components/README.md`, the roadmap note, `CHANGELOG.md`.
- Builds on #150 (merged: per-subsystem time grids, `time_history`, `time_weighted_mean`). The circuit API (#149, `add-circuit-api`) is not merged; well roles come from `component_idx` until it lands and from `WellComponent.ROLE` after (its D9), whichever order the two land in.
- Planned to land before the RevORC surface code (design open question 4), so `RevOrcSurface` implements `cost_items` directly and the stopgap hook in `add-revorc-coupling` D8 is not needed.
