# Tasks

## 1. Pin today's behavior

- [x] 1.1 Add unit tests that call each cost function in `doublet.py` with fixed inputs and pin its output: drilling per role, permitting, exploration, surface pipe, turbine, pump, cooler/condenser grouping, cooling parasitic power, production pump parasitic power, CRF, LCOE, specific investment cost, OPEX. Verify they pass on unchanged code.
- [x] 1.2 Confirm every template records node detail, so D7's `ConfigError` changes no golden. Verify with a test over `templates/`.
- [ ] 1.3 Record the gaps listed in design D7 in `.agent/FINDINGS.md` (F23 to F29), linking #84, #99 and other issues where they exist; open issues for the rest after asking the person.

## 2. Interface

- [x] 2.0 Add the abstract `net_output(basis)` to the surface base class and implement it in every surface (D3a); the economic component reads net output only through it. Verify the "surface without the method" scenario and the goldens.
- [x] 2.1 Add `CostItem` (with `om_basis: OmBasis` and `fixed_om_usd_per_year`, D10), `OmBasis`, `CostCategory`, `SizingBasis` and `DrillingQuantity` in `core/`, and `FlowComponent.cost_items` raising `NotImplementedError`. Verify with unit tests, including the registry test that every flow type implements it (expected to fail until task 3 is done; mark it `xfail` with a reason and remove the mark in 3.4).
- [x] 2.2 Change `EconomicComponent.solve` to take the components and the lifetime in seconds (D5); the orchestrator takes the lifetime from its `TimeStepping`, and `finalize()` passes both. Remove `_components` and `_lifetime`. Verify `just check` and the template goldens.

## 3. Move each formula into its owner

One commit per step; after each, `just check`, the task-1 tests and the template goldens pass.

- [x] 3.1 Reservoirs: return `[]`.
- [x] 3.2 Wells and grouped subsurface (numerical and RAFT): `drilling_quantities()` with default asset groups (D2) and production pump parasitic power as cost items, each on the component's own time grid; the economic component prices drilling per group. Remove `well_sections()`, `WellSection` and `HasWellSections` if open question 3 is answered yes, and rewrite their two tests. Verify the split-well and different-time-grids scenarios.
- [x] 3.3 `GraphSurface`: turbine, pump, cooler/condenser cost items and cooling parasitic power, moving the BAC coefficients with them (to `components/surface/plant_costs.py`); surface pipe item; `ConfigError` without node detail. The economic component reads the surface pipe and plant CAPEX and all parasitic power from the items, and the moved code is deleted from it; the registry test's `xfail` goes with the last unimplemented class. Verify the plant CAPEX scenario on every template.
- [x] 3.4 Economic component: sum every item by category into `EconomicState` (`DRILLING` items into `CAPEX_well`); O&M per D10. Verify with a stand-in surface that is not a `GraphSurface` (the non-TESPy scenario), a stand-in item with its own fixed O&M (D10), and the "unchanged results" scenario with `just test --all`.

## 4. Results-neutral fixes

One commit each; every golden unchanged.

- [x] 4.1 F26: `ConfigError` for CO2 with an open tower at config load (D15). Verify the scenario.
- [x] 4.2 F24: heat-exchanger cost items, `HxCostBasis`, coefficients defaulting to 0 (D14). Verify both scenarios and the goldens.
- [x] 4.3 F27: `SizingAccumulators` updated in `record_step` and the held-step path, `_sizing_quantities()` on every component, and cost sizing and `net_output` read from them (D13). Verify the `save_interval: 3` and `None` scenarios, a sub-stepped run counting each step once, and the goldens.

## 5. Result-changing fixes

One commit each. Update only the goldens each changes, from runs Chad has checked, and name them in the commit message.

- [x] 5.1 F23, running cost: `PumpOrValve` costed as a pump on its mean pump-mode power (D12, item 1).
- [x] 5.2a F23, startup sizing plumbing, results-neutral: `StartupPumpSizing` and the economic config's `startup_pump_sizing`; `delta_p_friction` on numerical wells and grouped subsurfaces (RAFT's from its reported profile); each component's friction in its sizing accumulators, with `RunningMean.first`; `starts_flow()` and `startup_friction_loss_Pa()` on every flow component; `CostContext.loop_friction_loss_Pa` (D12, item 2).
- [x] 5.2b F23, startup power: price the `PumpOrValve` on the larger of its running and startup power (D12, item 2). Verify both D12 scenarios.
- [x] 5.2c F23, `startup_pump_power_fraction` (default 1.0): scale the startup power without changing the estimate; results-neutral at the default.

## 6. Docs and release

- [x] 6.1 Cite each moved formula's source in its docstring; add a GETEM entry to `docs/SOURCES.md` and list the cost formulas under Adams2020genGEO (D16). Update `docs/components/economics.md`, `docs/architecture/components.md`, `src/tango_core/README.md`, `src/tango_core/components/README.md` and `components/AGENTS.md` (how to cost a new component, including one that wraps an external model), and the roadmap note that recorded keeping the central component. Run `just docs-gen` and `just docs-build`.
- [x] 6.2 Add `CHANGELOG.md` entries under `[In Development]`: the internal change, the fixes, and the LCOE changes from 5.1 and 5.2.
- [x] 6.3 Run one template for real and compare `.econ.csv` with a run on `main`.
- [ ] 6.4 Update `add-revorc-coupling` D8 and open question 11 (and the RevORC tasks) to use `cost_items` directly, once open question 4 is answered.
