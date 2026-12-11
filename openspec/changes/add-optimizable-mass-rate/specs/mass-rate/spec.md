## ADDED Requirements

### Requirement: The mass rate is constant, scheduled, or a polynomial

`sim_config.mass_rate` SHALL be one of three schemes, selected by `scheme`: `constant` (`value`), `schedule` (`times` in s, `values` in kg/s), or `polynomial` (`coefficients` in kg/s, `duration` in s). A bare number SHALL be read as `constant` and written back as the number.

#### Scenario: A bare number

- **WHEN** a config gives `mass_rate: 149.0`
- **THEN** it runs at a constant 149 kg/s, and `to_dict` writes `mass_rate: 149.0`

### Requirement: Each sync interval runs at the scheme's average over it

Each sync interval SHALL run at the scheme's exact time average over the interval. A schedule SHALL be linear between its times and flat outside them.

#### Scenario: A ramp averaged over yearly steps

- **WHEN** a schedule ramps from 40 to 60 kg/s over the first two years of a run with yearly steps, then holds
- **THEN** the yearly rates are 45, 55, 60 and 60 kg/s

### Requirement: A polynomial is in normalized time and holds after its duration

A polynomial's rate SHALL be `Σ c_k (t / duration)^k` up to `duration`, and its value at `duration` after it.

#### Scenario: A polynomial past its duration

- **WHEN** a polynomial with `duration` of 10 years is used in a 20-year run
- **THEN** every interval after year 10 runs at the polynomial's value at year 10

#### Scenario: A constant polynomial

- **WHEN** a polynomial's coefficients are `[60.0, 0.0, 0.0]`
- **THEN** the run's LCOE equals that of `mass_rate: 60.0`

### Requirement: A mass rate that is not positive fails the run

A workflow SHALL raise `MassRateError` when its polynomial rate is zero or negative anywhere over the run, found exactly from the polynomial's ends and the real roots of its derivative. `MassRateError` SHALL be an infeasible-design exception for an optimizer, and SHALL NOT be a `ConfigError`.

#### Scenario: A dip below zero

- **WHEN** a polynomial is positive at both ends of the run but negative in between
- **THEN** building the workflow raises `MassRateError` naming the time and rate of the minimum

#### Scenario: In a search

- **WHEN** an optimizer evaluates a design whose polynomial rate dips below zero
- **THEN** the design is infeasible and the search continues

### Requirement: An opt app searches the shape its template gives

An opt app that searches the mass rate SHALL take the decision variables for it from its template's `mass_rate`: one for a number, one per time of a schedule with the app's flow bounds, or one per coefficient of a polynomial, `c0` with the flow bounds and each higher coefficient within plus or minus the bounds' span. The times of a schedule and the degree and duration of a polynomial SHALL NOT be set in the app's code.

#### Scenario: A schedule at five times

- **WHEN** `opt_hydro_sf_electric`'s template gives a schedule at years 0, 5, 10, 15 and 20
- **THEN** the search has a decision variable for the rate at each of those times, named `mass_rate_0y_kg_per_s` to `mass_rate_20y_kg_per_s`, each with the app's flow bounds

#### Scenario: Changing the times

- **WHEN** the template's schedule is changed to years 0 and 10
- **THEN** the search has two flow variables, with no change to the app script

#### Scenario: A constant template

- **WHEN** the template gives a number
- **THEN** the search has the one variable `mass_rate_kg_per_s`, as before this change
