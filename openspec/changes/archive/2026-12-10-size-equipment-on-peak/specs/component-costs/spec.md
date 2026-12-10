## MODIFIED Requirements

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

### Requirement: A `PumpOrValve` is costed as a pump

A `PumpOrValve` node SHALL report one pump cost item, sized on the larger of its running power, reduced by the sizing basis over its pump-mode steps, and its startup power.

#### Scenario: A thermosiphon that never needs a pump

- **WHEN** a `PumpOrValve` resolves to a valve on every step, in a circuit without a production-well pump
- **THEN** its cost item is priced on the startup power, which is greater than 0

#### Scenario: A production-well pump starts the flow

- **WHEN** the circuit has a production well with a pump
- **THEN** the `PumpOrValve`'s startup power is 0, and it is priced on its running power only

## ADDED Requirements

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
