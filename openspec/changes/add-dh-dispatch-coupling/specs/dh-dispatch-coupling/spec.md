## ADDED Requirements

### Requirement: A dispatch model is called through a contract

A dispatch model SHALL be coupled through the module SDK's `dispatch` contract: TANGO SHALL send the inputs of every milestone year in one `solve` call and SHALL read back the results of every milestone. TANGO SHALL NOT read the dispatch model's result files or set its environment variables.

#### Scenario: One call per iteration

- **WHEN** a coupled run performs one coupling iteration
- **THEN** the dispatch model is solved exactly once, for all milestone years together

#### Scenario: Module missing

- **WHEN** a config couples a dispatch model whose module is not installed
- **THEN** building the workflow fails with a `ConfigError` naming the module and its install command

### Requirement: Brine conditions per milestone come from TANGO's run

For each milestone year, TANGO SHALL pass the time-weighted mean production mass rate, production temperature and wellhead pressure over the period the milestone stands for, and the configured minimum injection temperature.

#### Scenario: The reservoir cools

- **WHEN** TANGO's production temperature falls over the run
- **THEN** each later milestone receives a lower production temperature than the one before

### Requirement: The coupling iterates until the brine conditions settle

TANGO SHALL alternate between its run and the dispatch model, feeding the dispatch model's reinjection temperatures into TANGO's injection, until every milestone's production temperature changes by less than the configured tolerance between iterations. If the configured maximum number of iterations is reached first, TANGO SHALL raise a convergence error naming the milestones that did not settle.

#### Scenario: Converged run

- **WHEN** two consecutive iterations give production temperatures within the tolerance for every milestone
- **THEN** the run ends and records the number of iterations and the last change per milestone

#### Scenario: Not converged

- **WHEN** the maximum number of iterations is reached with a milestone still changing by more than the tolerance
- **THEN** a convergence error names that milestone and its last change

### Requirement: Reinjection temperature reaches the injection well

Each TANGO step SHALL inject at the flow-weighted, day-weighted mean of the dispatch model's hourly reinjection temperature over the representative hours that belong to the step's milestone period.

#### Scenario: First iteration

- **WHEN** no dispatch result exists yet
- **THEN** the injection uses the configured minimum injection temperature

### Requirement: RevORC follows the dispatch model's schedule

When a dispatch model is coupled, the RevORC surface SHALL take its representative days, their weights and its mode per hour from the dispatch results, and SHALL reject a schedule that reverses between heat-pump and ORC operation without a full OFF hour.

#### Scenario: Mode codes

- **WHEN** the dispatch model reports `revORC_mode` 1, 2 or 0 for an hour
- **THEN** the RevORC surface evaluates that hour in `orc`, `hp` or `off` mode

#### Scenario: Reversal without an OFF hour

- **WHEN** the dispatch schedule goes from heat pump to ORC in consecutive hours
- **THEN** the run fails with an error naming the milestone and the hour

### Requirement: Results are checked at the interface

TANGO SHALL reject dispatch results with non-finite numbers, a reinjection temperature outside the range from the minimum injection temperature to the production temperature, representative-day weights that are not positive or do not sum to the days of the year, or an unknown mode code, and SHALL treat an infeasible or unsolved MILP as an error naming the milestone and the solver status.

#### Scenario: Infeasible milestone

- **WHEN** the dispatch model reports a milestone as infeasible
- **THEN** the run fails with an error naming the milestone and the solver status, and no zero dispatch is used
