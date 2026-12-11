# component-costs Specification

## Purpose

Lets each TANGO component report its own costs, and the economic component combine them with project-level costs into CAPEX, O&M and levelized cost, so that a new kind of component is costed without changing the economic component.

## Requirements

### Requirement: Every flow component reports its costs

Every registered flow component SHALL implement `cost_items(basis, context)`, returning a list of cost items. The base class SHALL raise `NotImplementedError`. A component without costs SHALL return an empty list.

#### Scenario: Component without an implementation

- **WHEN** a flow component class that does not implement `cost_items` is costed
- **THEN** `NotImplementedError` is raised naming the class, instead of a cost of 0

#### Scenario: Reservoir has no costs

- **WHEN** a reservoir component is asked for its cost items
- **THEN** it returns an empty list

#### Scenario: Every registered type implements it

- **WHEN** the test suite iterates over every flow type in the component registry, including grouped components and components that wrap an external model
- **THEN** each class implements `cost_items`, or the test fails naming it

#### Scenario: A surface that is not a TESPy network is costed

- **WHEN** a surface component other than `GraphSurface` reports a cost item of category `SURFACE_PLANT`
- **THEN** its `capex_usd` is counted in `CAPEX_surface_plant` and `CAPEX_total`, without any change to the economic component

### Requirement: Each component sizes its costs on its own time grid

A component SHALL compute its cost items for a sizing basis from sizing accumulators that it updates on every accepted step on its own time grid, whatever its `save_interval`. For `SizingBasis.AVERAGE` this SHALL be the time integral divided by the elapsed time. For `SizingBasis.PEAK` this SHALL be the value of largest magnitude over those steps, with its sign kept. A step that the convergence loop solves again SHALL be counted once.

#### Scenario: Components on different time grids

- **WHEN** the surface and a production well with a pump record on different time grids
- **THEN** each one's cost items and parasitic power are averaged over its own steps, and the results equal today's

#### Scenario: Recording every n-th step does not change costs

- **WHEN** a run with `save_interval: 3` is compared with the same run at `save_interval: 1`
- **THEN** every cost item, on the average and on the peak, and the LCOE agree to within floating-point summation error

#### Scenario: Recording turned off

- **WHEN** a component has `save_interval: None`
- **THEN** its cost items are still computed from its accumulators

#### Scenario: The peak of a negative quantity

- **WHEN** a quantity reported on successive steps is 1, -3, 2 and 3
- **THEN** its peak is -3

### Requirement: Surfaces report their net output

The surface base class SHALL declare an abstract `net_output(basis)` returning net electric and net thermal power. The economic component SHALL read net output only through it.

#### Scenario: A surface without the method

- **WHEN** a surface class that does not implement `net_output` is instantiated
- **THEN** a `TypeError` is raised, instead of an `AttributeError` at the end of the run

### Requirement: Each item's O&M comes from exactly one basis

Every cost item SHALL name its O&M basis with `OmBasis`: `CAPEX_FRACTION` or `FIXED`. The economic component SHALL compute annual O&M as the O&M fraction times the CAPEX of the `CAPEX_FRACTION` items, plus the `fixed_om_usd_per_year` of the `FIXED` items, less the by-product credit.

#### Scenario: Every item uses the CAPEX fraction

- **WHEN** every reported item has `OmBasis.CAPEX_FRACTION`
- **THEN** `OPEX` and `LCOE` equal today's values

#### Scenario: An item with its own O&M

- **WHEN** one item has `OmBasis.FIXED`, a CAPEX `C` and a fixed O&M `F`
- **THEN** `OPEX` includes `F` and not the O&M fraction of `C`

#### Scenario: Both bases on one item

- **WHEN** an item is constructed with `OmBasis.CAPEX_FRACTION` and a nonzero `fixed_om_usd_per_year`
- **THEN** a `ValueError` is raised instead of ignoring one of the two

### Requirement: Surface plant costs come from the surface

`GraphSurface` SHALL report a cost item for every turbine, injection pump and cooler or condenser group that the economic component costs today, and the cooling parasitic power, computed with today's formulas.

#### Scenario: Same plant CAPEX as before

- **WHEN** a template with a TESPy ORC plant is run
- **THEN** the sum of the surface's surface-plant cost items equals today's `CAPEX_surface_plant` to within `rel=1e-12`

#### Scenario: Missing node detail is an error

- **WHEN** a `GraphSurface` with `record_node_detail` off is asked for its cost items
- **THEN** a `ConfigError` states that plant costing needs node detail, instead of returning a plant CAPEX of 0

### Requirement: A `PumpOrValve` is costed as a pump

A `PumpOrValve` node SHALL report one pump cost item, sized on the larger of its running power, reduced by the sizing basis over its pump-mode steps, and its startup power.

#### Scenario: A thermosiphon that never needs a pump

- **WHEN** a `PumpOrValve` resolves to a valve on every step, in a circuit without a production-well pump
- **THEN** its cost item is priced on the startup power, which is greater than 0

#### Scenario: A production-well pump starts the flow

- **WHEN** the circuit has a production well with a pump
- **THEN** the `PumpOrValve`'s startup power is 0, and it is priced on its running power only

### Requirement: Startup power comes from the loop's friction

Startup power SHALL be the loop's total frictional pressure loss at the first accepted step, times the mass rate, divided by the `PumpOrValve`'s inlet density and its efficiency. The loop friction SHALL exclude the turbines' pressure drop and the `PumpOrValve`'s own, and the drop across any node whose `p_out_megapascals` fixes the geofluid's outlet pressure.

#### Scenario: The turbine is not part of startup

- **WHEN** the loop friction for `CPG_electric` is computed
- **THEN** it excludes the turbine's pressure drop

#### Scenario: A fixed outlet pressure is not friction

- **WHEN** the loop friction for `CO2_AGS_ORC_electric` is computed
- **THEN** it excludes the drop across the preheater, whose `p_out_megapascals` fixes the CO2 side's outlet pressure

### Requirement: Startup pump sizing is configurable

The economic config's `startup_pump_sizing` SHALL select how the startup power is estimated, from `StartupPumpSizing`: `none` sizes no startup pump, and `first_step_friction`, the default, uses the loop's friction at the first step.

#### Scenario: No startup pump

- **WHEN** `startup_pump_sizing` is `none`
- **THEN** the loop friction passed to every component's `cost_items` is 0

### Requirement: The startup power can be scaled

The economic config's `startup_pump_power_fraction` SHALL multiply the startup power a `PumpOrValve` is sized on. It SHALL default to 1.0, SHALL be positive and finite, and SHALL NOT scale the running power.

#### Scenario: A tenth of the startup power

- **WHEN** `startup_pump_power_fraction` is 0.1 and the `PumpOrValve` never pumps
- **THEN** it is priced on a tenth of the power to push its first-step flow against the loop friction

#### Scenario: The running power is not scaled

- **WHEN** the `PumpOrValve`'s running power is larger than the scaled startup power
- **THEN** it is priced on its running power

#### Scenario: A share of zero is rejected

- **WHEN** `startup_pump_power_fraction` is 0, negative, or not finite
- **THEN** the config fails to load, and `startup_pump_sizing: none` remains the way to size no startup pump

#### Scenario: Every component reports its friction

- **WHEN** a flow type is registered
- **THEN** it implements `startup_friction_loss_Pa()`, and the base class raises `NotImplementedError` naming the class

#### Scenario: A plant path that splits

- **WHEN** the loop friction is needed and the surface's geofluid path from `inlet` to `outlet` splits or is joined by another stream
- **THEN** a `ConfigError` names the node where it does

#### Scenario: A loop whose wells an external simulator models

- **WHEN** the RAFT variant of `grouped_subsurface` reports its friction
- **THEN** it is computed from the well profile RAFT reports, with tango's own friction factor

### Requirement: Plant heat exchangers report a cost item

Every `HeatExchanger` node, and every `SimpleHeatExchanger` node that is not a cooler or condenser (those are priced as cooling towers), SHALL report a `SURFACE_PLANT` cost item, priced on area when its `cost_basis` is `AREA` and on heat duty otherwise. The cost coefficients SHALL default to 0.

#### Scenario: Default coefficients

- **WHEN** a template with heat exchangers runs with default economic config
- **THEN** each exchanger appears as a cost item with `capex_usd` 0, and LCOE equals its golden

#### Scenario: Area basis without a second side

- **WHEN** a `SimpleHeatExchanger` node sets `cost_basis: AREA`
- **THEN** a `ConfigError` is raised when the config loads

### Requirement: CO2 with an open cooling tower is rejected at load

A `GraphSurface` whose fluid is CO2 and that has a cooler or condenser node with `design: OPEN` SHALL raise `ConfigError` when the config loads.

#### Scenario: CO2 plant configured with an open tower

- **WHEN** such a config is loaded
- **THEN** a `ConfigError` names the node and suggests `design: CLOSED`, instead of a `KeyError` from the economic component at the end of the run

### Requirement: Drilling is priced per asset group

Wells and the grouped subsurface SHALL report drilling quantities with an asset group. The economic component SHALL price each asset group once, with lengths in the group summed before the cost formula is applied. By default, all vertical production sections SHALL form one group and each injection and horizontal section its own.

#### Scenario: Split production well pays one mobilization

- **WHEN** a doublet has `production_well_lower` and `production_well_upper` of the same diameter
- **THEN** their lengths are summed and priced once, and the drilling CAPEX equals today's

### Requirement: Project-level costs and financing stay central

The economic component SHALL compute permitting, exploration, drilling prices, CRF, O&M, capacity factor and levelized cost, and SHALL fill every existing `EconomicState` field by summing the reported items by category.

#### Scenario: Unchanged results

- **WHEN** the template regression suite runs after the refactor and the results-neutral fixes (design D17, steps 1 to 4)
- **THEN** every template's LCOE matches its golden value at `rel=1e-6` without any golden being changed, and every `EconomicState` field and `.econ.csv` column is present with the same meaning

### Requirement: The economic component gets its inputs as arguments

The economic component SHALL receive the components and the project lifetime as arguments to `solve`. No other object SHALL set its private attributes.

#### Scenario: Solving without a workflow

- **WHEN** a test builds the economic component and calls `solve` with a list of components and a lifetime
- **THEN** it computes the same results as a full workflow run with those components

### Requirement: Cost formulas are pinned by unit tests

Each cost formula SHALL have a unit test with fixed inputs and a pinned output, added before the formula moves.

#### Scenario: A formula changes by accident

- **WHEN** a moved formula returns a different value for the pinned inputs
- **THEN** its unit test fails, naming the formula

### Requirement: Equipment is sized on its peak load by default

The economic config's `sizing_basis` SHALL select the `SizingBasis` that equipment, and so its capital cost, is sized on. It SHALL default to `peak`. Parasitic power and the surface's net output SHALL be averaged whatever the sizing basis, since they are energy over the run.

#### Scenario: The turbine is priced on its largest output

- **WHEN** `EGS_electric` runs with no `sizing_basis` given, and its turbine's output falls over the run
- **THEN** the turbine's cost item is priced on its largest output

#### Scenario: Peak sizing changes only capital cost

- **WHEN** the same run is priced with `sizing_basis: peak` and with `sizing_basis: average`
- **THEN** the peak gives a larger plant CAPEX and LCOE, and the same net power, net heat, well CAPEX and pipe CAPEX

#### Scenario: The average restores the old sizing

- **WHEN** any template is priced with `sizing_basis: average`
- **THEN** its LCOE equals its golden from before this change
