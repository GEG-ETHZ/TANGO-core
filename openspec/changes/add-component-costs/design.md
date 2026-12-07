# Design

## Context

See `proposal.md` for the motivation. The current state that shapes the approach:

- `DoubletEconomicComponent` (`components/economic/doublet.py`) is the only concrete economic class. It is a plain `Component`, built from the config's `economic` block, outside the circuit. `SystemDirect.finalize()` sets its `_components`, `Workflow` sets its `_lifetime` (s, the end of the run's time grid), and it runs `solve()` once after the last step.
- What it reads:

| Cost | Read from | Sized on |
|---|---|---|
| Drilling | `well_sections()`: role, length, diameter | geometry |
| Production pump parasitic | `well_sections()` pump power history, on the well's own time grid | run mean |
| Surface pipe | `surface.well_spacing`, `pipe_diameter` | geometry |
| Turbine, injection pump, cooler/condenser | `GraphSurface.power_plant["nodes"]` keys and `history.node_history` | run mean |
| Cooling parasitic power | same | run mean |
| Net electric and thermal power | `surface.history.net_power_W`, `net_thermal_W` | run mean |
| Permitting, exploration | `project_maturity` only | constant |

- Drilling: injection and horizontal sections are costed one by one; all vertical production sections are summed into one length and costed once, so a split production well pays one mobilization. The formula is quadratic in length.
- Financing: CRF on the project lifetime, O&M as a fraction of CAPEX less by-product revenue, one capacity factor, `MainProduct` choosing LCOE or LCOH. No per-year cash flow.
- No unit test covers a cost formula. All 19 templates' LCOE values are pinned at `rel=1e-6` in `tests/regtest/test_templates.py`. `EconomicState` is the declared exception to State/History parity.
- `HasWellSections` (`components/well/base.py`) is already a per-component view for the economics: the seed of this change.
- #150 (merged 2026-11-18) gives each subsystem its own time grid and every component a `time_history`; every run mean is `time_weighted_mean` over the component's own steps. The surface and the wells can therefore be on different grids, and the economic component already averages each on its own.
- Well roles come from `component_idx == 0` (injection) and the inclination (horizontal). The circuit API (#149, not merged) replaces this with a class constant, `WellComponent.ROLE` (its D9).
- FlexGEO needs components that are not TESPy networks costed: the RevORC surface (per-module CAPEX and fixed O&M, `add-revorc-coupling` D8), models wrapped through the shared wrapper base (#162; `add-external-model-integration` assumes the component reports its own costs), and later storage components and CLG-SAM.
- CONTRIBUTING's commandments that bind the design: no silent base methods, encapsulated mutation (today's `finalize()` and `workflow.py` break it), unit suffixes, `StrEnum` for finite variants, goldens changed only from checked runs.

## Goals / Non-Goals

**Goals:**

- A new component type is costed by implementing one method on that component, without editing the economic component.
- Costing is explicit: a component without costs says so; nothing is costed as zero because a reader did not recognize it.
- The refactor does not change results. It is proven by the existing goldens plus new unit tests per formula.
- The cost gaps found while mapping the code are fixed in this change (D7). A fix that changes results is its own commit, with only the goldens it changes updated from checked runs (D17).

**Non-Goals:**

- See `proposal.md`.

## Decisions

### D1: One method, `cost_items(basis, context)`, on every flow component

`FlowComponent.cost_items(basis: SizingBasis, context: CostContext) -> list[CostItem]`. `context` (`CostContext`, a frozen dataclass) holds the inputs a cost needs from outside the component: the heat-exchanger prices from the economic config (D14), and from D12 the loop friction. The base raises `NotImplementedError`. A component with no costs (reservoirs) returns `[]`.

`CostItem` is a frozen dataclass:

| Field | Meaning |
|---|---|
| `name` | e.g. `"turbine:T1"`, unique within the component; the economic component qualifies it with the component's label (today its YAML key) |
| `category` | `CostCategory`: which `EconomicState` CAPEX field the item counts toward (below) |
| `capex_usd` | installed capital cost |
| `om_basis` | `OmBasis` (`StrEnum`, D10): `CAPEX_FRACTION` (default, every item today), O&M is the project fraction of `capex_usd`; `FIXED`, O&M is `fixed_om_usd_per_year` |
| `fixed_om_usd_per_year` | the item's own fixed O&M; used only with `OmBasis.FIXED`, and must be 0 otherwise (checked at construction) |
| `parasitic_power_W` | electric power the item draws (cooling fans, production pumps), subtracted from net power |

A name must be non-empty and every number finite; `CostItem` raises `ValueError` otherwise, so a NaN shows up at the item that produced it rather than as a NaN LCOE.

`CostCategory` has one member per `EconomicState` total a component can count toward: `DRILLING` (`CAPEX_well`, e.g. a downhole pump), `SURFACE_PIPE` (`CAPEX_surface_pipes`), and `SURFACE_PLANT` (`CAPEX_surface_plant`). Permitting and exploration stay with the economic component (D3).

Costs are computed after the run from the component's own history, so `cost_items` is a read-only method, not part of the solve. It is not stored in `state`.

`category` says which `EconomicState` CAPEX field an item counts toward. A component of a new kind picks the category of the equipment it replaces: the RevORC plant reports `SURFACE_PLANT`, so `CAPEX_surface_plant` keeps its meaning across surfaces. A category is added only with a new `EconomicState` field.

Alternative considered: a cost component per equipment item in the circuit. Rejected: equipment inside a TESPy network is not a TANGO component, and the circuit graph is for flow.

### D2: Drilling is reported as quantities and priced per asset group

Wells and the grouped subsurface report `DrillingQuantity(role, length_m, diameter_m, asset_group)` through a second method, `drilling_quantities()`, instead of a cost. The economic component prices them with the existing formula, one call per asset group, so lengths in one group are summed before the quadratic is applied.

`role` is the well's `WellRole`, decided as today (`component_idx` and inclination) until the circuit API lands, then by `WellComponent.ROLE` (#149 D9); `drilling_quantities()` does not change shape either way. `asset_group` defaults to today's rule (all vertical production sections in one group; each injection and horizontal section on its own), so results do not change. A config can name groups explicitly later; this change does not add that.

The default groups are named `production` and `<role>:<component_idx>` (e.g. `injection:0`), from the component that holds the section, so they are unique across the circuit. A group whose sections differ in role or diameter raises `ValueError`. Like `cost_items`, the `FlowComponent` base raises `NotImplementedError`, so a new kind of well is never drilled for free by omission; the reservoir and the surface return `[]`. A circuit with no production section pays no production drilling (F30, fixed in this change; until then it was charged one production mobilization for a well of length 0).

Alternative considered: each well costs itself. Rejected for now: a split production well would pay two mobilizations, which changes every split-well template's LCOE. This is the roadmap's "asset group" question; quantities plus groups answer it without a new component type.

### D3: The economic component keeps what belongs to the project

Permitting, exploration, the drilling price model (D2), CRF, the O&M fraction, the capacity factor, `MainProduct` and the levelized costs stay in the economic component. It sums `capex_usd` by category into today's `EconomicState` fields, and sums `parasitic_power_W` into net power as today.

### D3a: Surfaces report their net output through an abstract method

The economic component today reads `surface.history.net_power_W` and `net_thermal_W` by duck typing, so a surface without those fields (RevORC, an external plant) fails at the end of the run. The surface base class gains an abstract `net_output(basis: SizingBasis) -> NetOutput`, a frozen dataclass with `electric_W` and `thermal_W`. Electric power is net of the loads the plant's own solve models (for a TESPy plant, every `role: net_electric` node). Loads reported as cost items' `parasitic_power_W` (cooling fans, downhole pumps) are subtracted by the economic component (D3), not here. `GraphSurface` implements it from its recorded history, and from its accumulators after D13.

### D4: Sizing basis is passed in, average only

`SizingBasis` is a `StrEnum` with one member, `AVERAGE`: the time-weighted mean over every accepted step on the component's own time grid (#150), today's behavior. From D13 on, it is read from the component's sizing accumulators rather than from its recorded history. The economic component passes it to every `cost_items` call. Because each component sizes on its own grid, components on different grids (an hourly surface, a yearly reservoir, a monthly storage model) need no common resampling. #78 and #55 add members (peak, first or last year) and decide where the choice is configured; components then size from their own history for the requested basis.

### D5: The economic component gets its inputs as arguments

`EconomicComponent.solve(components, lifetime)`, with the lifetime in seconds (SI, no suffix), called by `finalize()`. The orchestrator takes the lifetime from the `TimeStepping` it is built with (`end`, the same value as `SimConfig.end`), so `Workflow` no longer sets anything on the economic component. The private `_components` and `_lifetime` and their assignment from outside go away. `solve` raises `ValueError` for a lifetime that is not positive and finite.

### D6: Pin the formulas before moving them

Before any code moves, add unit tests that call each current cost function with fixed inputs and pin its output (drilling per role, permitting, exploration, pipe, turbine, pump, cooler/condenser grouping, parasitic power, CRF and LCOE). They must pass unchanged after every step, together with the template goldens.

### D7: Gaps found while mapping the code are fixed here, one commit each

The gaps are recorded in `.agent/FINDINGS.md` (F23 to F29). This change fixes:

- F23, uncosted `PumpOrValve` (D12; changes goldens);
- F24, uncosted plant heat exchangers (D14; zero cost by default, no golden change);
- F26, the CO2 open-tower `KeyError` (D15; no golden change);
- F27, means over sub-sampled records when `save_interval > 1` (D13; no golden change, since no template sets it);
- F28, a silent plant CAPEX of 0 when `record_node_detail` is off: a `GraphSurface` asked for cost items with it off raises `ConfigError`. No golden changes (every template records node detail; pinned by `test_cost_formulas.py`).

It records, but does not fix:

- F25, the water-only cost factors (#99);
- F29, the cost formulas' missing primary sources (D16).

Every other moved formula keeps its current behavior.

### D8: Each cost is discounted in its own year

Decided 2026-11-17. A cost that falls at a given time (a periodic re-stimulation, #93; a replacement) is discounted at that time, not converted to an equivalent annual cost. `CostItem` gets a schedule of dated costs when the first periodic item is added; this change adds no periodic items, so it adds no schedule field yet. The same change adds costs that scale with use over the run (injected water, #90 and flexgeo#39; makeup working fluid, #62), which are dated by the year the use happens, and year-dated investment such as the multi-year dispatch model's investment path.

Discounting each year's cost consistently means discounting each year's energy too: LCOE becomes the discounted sum of costs over the discounted sum of energy, year by year. For a constant yearly energy and O&M this equals today's annuity formula, `CAPEX (CRF + f_om) / E`; with energy that changes from year to year (every TANGO run) it does not, so it changes every template's LCOE. That year-by-year cash flow is therefore its own change, with its own regression update, before or together with #93. This change keeps today's annuity.

### D9: No separate cost export

Decided 2026-11-17. Per-item costs are not exported as a new table. `.econ.csv` exists only for legacy reasons; the YAML output (`Workflow.to_dict()`) is the complete record of a run.

### D10: Each item's O&M comes from exactly one basis, named by a `StrEnum`

Today O&M is `opex_cost_fraction × CAPEX_total`, less the by-product credit. The RevORC plant's authors will provide a fixed O&M per module, and adding that on top of the fraction of the same plant's CAPEX would count its O&M twice. So:

Each `CostItem` names its O&M basis with `OmBasis`, a `StrEnum` with two members: `CAPEX_FRACTION` (the project's `opex_cost_fraction` of the item's CAPEX) and `FIXED` (the item's own `fixed_om_usd_per_year`). Exactly one applies to each item, so neither double counting nor a silently ignored figure is possible: constructing an item with `CAPEX_FRACTION` and a nonzero `fixed_om_usd_per_year` raises `ValueError`. A `FIXED` item with 0 is allowed and means the item has no O&M.

`O&M = opex_cost_fraction × Σ capex_usd (items with CAPEX_FRACTION) + Σ fixed_om_usd_per_year (items with FIXED) − by-product credit`

Project-level CAPEX (permitting, exploration, drilling) is in the first sum. Every item in this change uses `CAPEX_FRACTION`, so the formula equals today's and no result changes. The first item with its own O&M is the RevORC plant.

Alternatives considered: always apply the fraction and add each item's fixed O&M on top (rejected: it double-counts any plant whose authors give a full O&M figure); `fixed_om_usd_per_year: float | None` with `None` meaning the fraction (rejected: `None` as a hidden variant marker, where CONTRIBUTING asks for a `StrEnum`).

### D11: External and grouped components implement the same method

Components that wrap an external model (RAFT today; the RevORC plant, GOLEM and other models through the wrapper base of #162) implement `cost_items` and, for wells, `drilling_quantities` like any other component, from their own history. The wrapper base does not add a cost interface; cost belongs to the component, not to the model it wraps. A grouped component (`grouped_subsurface` today, nested subsystems in #133) reports the items and quantities of its inner parts, with names that keep the parts apart. The registry test (spec, "Every registered type implements it") covers all of them.

### D12: A `PumpOrValve` is costed as a pump, sized for startup as well as for running

A `PumpOrValve` node is a pump in hardware even when the solve resolves it to a valve: a thermosiphon does not start by itself, so a pump must start the flow (#84). It reports one `SURFACE_PLANT` item, priced with the pump formula on the larger of two powers:

1. **Running power:** its mean electric power over the accepted steps on which it resolved to a pump (0 if it never did). This uses the pump-mode steps only, not every step, so a pump needed for part of the run is sized for when it runs.
2. **Startup power:** `Δp_startup × ṁ / ρ_in / η`, with `ṁ` the mass rate, `ρ_in` the node's inlet density, and `η` its configured efficiency, all at the first accepted step.

When the circuit has a production-well pump, that pump starts the flow, and the `PumpOrValve` is sized on running power alone (open question 7). A component says it starts the flow through `starts_flow()`, which is `False` in the base class and `True` on a `*WithPump` production well whose `target_extraction_pressure` is above 0.

How the startup power is estimated is a `StartupPumpSizing` `StrEnum`, set by the economic config's `startup_pump_sizing`, so other estimates can be added without replacing this one:

- `NONE`: no startup pump; the `PumpOrValve` is priced on running power only.
- `FIRST_STEP_FRICTION`, the default: the loop's friction at the first step, at the design mass rate, as below.

`FIRST_STEP_FRICTION` gives a sufficient startup power, not the least one, and is conservative on purpose: a low-fidelity model tends to be optimistic, so it should overstate this cost rather than understate it. The run shows the design flow carries itself, so a pump that pushes that flow against the full friction, with no help from buoyancy, gets the plant going. A slower flow lets both legs exchange more heat with the rock, the production leg cooling and the injection leg warming, so whether a slower flow carries itself takes solving the loop at reduced flows. Checked on 2026-12-07 for `CPG_electric`: at 25% and 10% of the design flow the `PumpOrValve` never pumps on any step, and the startup power at those flows would be 27 kW and 4 kW against 453 kW at the design flow. The power scales with about the square of the flow, since the reservoir's Darcy drop (17.0 of the loop's 18.2 bar) is linear in it. So in `CPG_electric` this member overstates the least startup power about a hundredfold, which raises its LCOE by 5.2% where a pump sized on the least power would add about 0.2%. Against a start from rest at the design flow it errs slightly low, because the first step's production leg is already warm; in `CPG_electric` the wells carry only 1.1 bar of the friction, so the difference is a few percent.

The search for the least startup power was tried and set aside on 2026-12-07. In TANGO's physics a CO2 loop has no lowest flow that carries itself: `CPG_electric` carries itself at 1% and 0.3% of the design flow, with one-day as well as one-year steps, because at small flows the buoyancy (each leg lagging the rock's temperature) and the friction both scale with the flow, so their ratio stays near 90:1. A search would run down to whatever floor it was given. Probing a reduced flow also solves the whole plant off-design: `AGS_ORC_electric` at 10% fails in its ORC feed pump, whereas a real startup bypasses the turbine or the ORC. Instead, the economic config's `startup_pump_power_fraction` (default 1.0) scales the startup power, so a study can size the pump on a share of the conservative estimate (0.1 for a tenth of it) without changing the estimate. It scales only the startup term; the pump is still priced on the larger of its running power and the scaled startup power.

At startup both legs of a stagnant loop have the same density, so there is no buoyancy drive. The pump must then overcome the loop's friction, so `Δp_startup` is the sum of each component's frictional pressure loss at the first step:

- wells: `delta_p_friction` (lumped wells record it today; numerical wells gain it, summed over their cells by `_march`);
- grouped subsurface: its own `delta_p_friction`, the sum of its segments' for the numerical variant. RAFT reports no friction, since its pressures mix the gravity head with friction, so the RAFT variant computes it from the well profile RAFT reports (node positions, pressures, and enthalpies, and element mass rates) with tango's own Darcy-Weisbach and friction factor (`profile_friction_loss_Pa`), the same calculation a numerical well makes per cell. Its `friction_model` defaults to Haaland, which comes out 0 to 2% below the Churchill (1977) factor RAFT uses, at the template's diameter and roughness;
- reservoir: `delta_p_darcy`;
- surface: `dP_pipe` plus the pressure drop across each node on the geofluid's path from `inlet` to `outlet`, except turbines (bypassed at startup), compressors (pumps drive the flow), and valves and the `PumpOrValve` itself (opened fully). A node whose `p_out_megapascals` fixes the geofluid's outlet pressure is left out too: its drop is whatever the config sets, the way a throttle's is, not friction. The CO2 templates fix exchanger outlet pressures to give TESPy a good starting point, and counting those drops made `CO2_AGS_ORC_electric`'s preheater 98% of its loop friction (a 2,173 kW startup pump instead of 47 kW). Leaving the node out also leaves out its own friction, which errs low. A two-sided `HeatExchanger` counts its geofluid side. A path that is not a single chain (it splits at a separator, or another stream joins it) raises `ConfigError`, since it has no single sum of pressure drops; every template with a separator has a production-well pump, so none reaches it.

Each component records its step's friction in its sizing accumulators (D13), under `FRICTION_LOSS_QUANTITY` (the surface records the gathering pipe's under its own name and reads its nodes' connection pressures from node detail), and reports its share through `startup_friction_loss_Pa()`, from the first step's values. The base class raises `NotImplementedError`. The economic component sums every component's share, or uses 0 under `NONE` or when a component starts the flow, and passes the total to `cost_items` (D1) in `CostContext.loop_friction_loss_Pa`.

On the first step, this loop friction matches a reconstruction from the numerical wells' cell profiles and the plant's TESPy connections to within 3e-15 in all ten thermosiphon templates with numerical wells. In every one, the first step's buoyancy equals the loop friction plus the turbine drop plus the throttling (the valve, and the nodes with a fixed outlet pressure) to within 1e-4 Pa.

Alternatives considered:

- Size on the thermosiphon's whole driving power at the first step, `(ρ_cold − ρ_hot) g H × ṁ / ρ / η`. Rejected: in steady flow that drive also covers the turbine's pressure drop and the valve's throttling. Neither has to be overcome at startup. Across the thermosiphon templates it overstates the startup power by 1 to 73 times, and in `CPG_electric` and `CO2_EGS_electric` the turbine takes most of the drive, so the startup pump would come out about the size of the turbine.
- Get RAFT's friction by subtracting the gravity head from its pressure drop. Rejected: a well's friction is about 0.1% of its hydrostatic head, so a small error in the density average becomes a large one in the friction. On the numerical wells, where the friction is known, this gave errors of 11% to nearly 3000%; doing better needs RAFT's own discretization.
- Rebuild RAFT's friction with its own Churchill factor and Reynolds numbers. Rejected: it depends on how RAFT computes friction rather than on the state it reports.
- Price every well's friction at the injection wellhead's density and viscosity (a cold loop). Rejected: CO2 near its critical point at the wellhead is far less dense than down the well, so in `CO2_AGS_direct_heat` this overstated the loop friction by 25%.

### D13: Sizing quantities accumulate on every accepted step

Every component keeps running totals of the quantities it sizes on, in a `SizingAccumulators` field (`sizing`) next to `time_history`. They are updated on every accepted step, whatever `save_interval` is (including `None`). Each quantity has its own `RunningMean`: the sum of its values, the sum of each value times its step length, the count, and the elapsed time. A quantity is counted only over the steps that report it, so a quantity present on some steps only (D12's pump-mode power) has its mean over those steps.

D12 adds the value at the first step (`RunningMean.first`). A running maximum is added with the first sizing basis that needs one.

`record_step` updates them before its `save_interval` check. The sub-stepped path (`hold_step_record` / `record_held_steps`) holds each step's contribution and adds it only when the interval is accepted, so a step re-solved by the convergence loop is counted once. Each component names its quantities by implementing `_sizing_quantities()`, which returns the current step's values; the base class raises `NotImplementedError`.

Costs are not accumulated: they are nonlinear in size (pump power to the 0.7, turbine power to the 0.745, cooling duty to the 0.8), so the component sizes first and then costs. Energy over the run (net electric and thermal) is an accumulated integral too. Per-year totals, which D8's year-by-year cash flow needs, are added in that change.

While every step has the same length the mean is computed as `Σ value ÷ count`, otherwise as `Σ value·Δt ÷ Σ Δt`, with the same operations in the same order as `time_weighted_mean` over a history recorded at `save_interval = 1`. So the means are bit-identical to today's, and no golden or pinned value changes.

### D14: Plant heat exchangers report a cost item, zero by default

Each `HeatExchanger` node, and each `SimpleHeatExchanger` node that is not a cooler or condenser, reports a `SURFACE_PLANT` item, `heat_exchanger:<node>`. Coolers and condensers are left out because they are already priced as cooling towers; an exchanger item as well would count them twice once the coefficients are set. A node's `cost_basis` (`HxCostBasis`, a `StrEnum`) picks the formula:

- `AREA`: `PPI_HX × (a × A + b)`, genGEO's form, with `A = kA / U`. TESPy gives `kA` for a `HeatExchanger`, and the node config must give `U` (`overall_heat_transfer_coefficient_W_per_m2K`). Only a `HeatExchanger` accepts `AREA`, since a `SimpleHeatExchanger` has no second side and so no `kA`.
- `DUTY` (default): `PPI_HX × c × |Q|`.

`Q` and `kA` are run means, like every other plant size; `kA` is recorded only for nodes with `cost_basis: area`. Both formulas get the same installed markups as the other plant equipment. The coefficients `a`, `b` and `c` are economic config fields (`hx_area_cost_usd_per_m2`, `hx_fixed_cost_usd`, `hx_duty_cost_usd_per_W`) that default to 0 and reach the surface through `CostContext`, so every exchanger appears in the cost items while results stay the same. Turning costs on is a config change plus a golden update. A `cost_basis` or `U` that cannot be priced (an unknown basis, `area` on a `SimpleHeatExchanger`, `area` without a positive `U`, `U` without `area`, either on another node type) raises `ConfigError` at load.

### D15: CO2 with an open cooling tower is rejected when the config loads

The cooling-tower cost has no coefficient for CO2 with an open tower; today that raises a `KeyError` deep in the economics. An open tower cools water in contact with air. A CO2 plant using one needs an intermediate condenser between the CO2 and the tower water, and the cost model has none. A `GraphSurface` whose fluid is CO2 and that has a cooler or condenser node with `design: OPEN` raises `ConfigError` at load, naming the node and suggesting `design: CLOSED`. No template uses the combination.

### D16: Cost formulas cite what they come from

The surface cost formulas are genGEO's (`docs/SOURCES.md#adams2020gengeo`, its code read directly), which cites no primary source. The pump term `1750 × hp^0.7` is part of GETEM's pump correlation (DOE 2016, as cited by GEOPHIRES-X). GETEM also applies an installation factor and a per-pump size limit, which genGEO dropped. Each moved formula's docstring cites `docs/SOURCES.md`. `SOURCES.md` gains a GETEM entry, and the genGEO entry's "Used for" lists the cost formulas. F29 records that the primary sources and the PPI base year are not yet verified.

### D17: One golden-changing fix per commit, after the refactor

Order:

1. The interface and formula moves (no result changes).
2. F26 (D15).
3. F24 (D14).
4. F27 (D13).
5. F23 (D12), in two commits:
   - running-mode cost of `PumpOrValve`;
   - startup sizing.

Steps 1 to 4 must leave every golden unchanged. Each commit in step 5 updates only the goldens it changes, from runs Chad has checked (CONTRIBUTING rule 17), and its message names them.

## Risks / Trade-offs

- **A large diff for no change in numbers.** Mitigation: D6's pinned tests, then one commit per moved formula, each with both test sets green.
- **Two interfaces for wells** (`cost_items` and `drilling_quantities`). Accepted: drilling is the one cost that is nonlinear across components.
- **Conflict with the circuit API (#149)**, which edits the well roles and the orchestrator's component keys. Mitigation: `drilling_quantities()` keeps its shape whichever lands first (D2); the second to land rebases.
- **The RevORC plant needs this before MS4.2.** Mitigation: the refactor changes no results, so no regression update gates it; tasks 1 to 3 are the critical path. The fixes (D12 to D15) and the docs can follow without blocking RevORC.
- **D12 changes the LCOE of every template with a `PumpOrValve`.** Mitigation: its own two commits, last in the order (D17), with checked runs.
- **First-step friction stands in for startup.** At real startup the legs are at the rock's temperature, not the first step's, so the densities and viscosities differ somewhat. Accepted as an estimate until #84 models startup.

## Open Questions

1. Resolved: #150 merged on 2026-11-18; this change builds on it.
2. Resolved: each cost is discounted in its own year (D8).
3. Resolved: `well_sections()`, `WellSection` and `HasWellSections` are removed (task 3.2). Geometry moved to `drilling_quantities()` (D2) and downhole pump power to a `downhole_pump` cost item (D1); the two tests that used them were rewritten against those.
4. Does this change land before the RevORC surface code (`add-revorc-coupling` open question 11)? Recommendation: yes. It changes no results, so it can land before the MS4.2 deadline (end of January 2027) without a regression update, and `RevOrcSurface` then implements `cost_items` directly (per-module CAPEX and fixed O&M times `n_modules`, category `SURFACE_PLANT`) instead of adding the stopgap hook and removing it later. The RevORC cost data will exist: its authors agreed on 2026-11-20 to provide plant cost models, in a form still to settle (`add-revorc-coupling` D8, open question 6).
5. Resolved: no separate cost export (D9).
6. Resolved: an item's O&M comes from exactly one basis, `OmBasis.CAPEX_FRACTION` or `OmBasis.FIXED` (D10).
7. Resolved: in a loop with a production-well pump (`hydro_ORC_electric`, `hydro_direct_heat`), that pump starts the flow, so the `PumpOrValve` has no startup term and is sized on running power only (D12).
