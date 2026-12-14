# Design

## Context

- `sim_config.mass_rate` is a discriminated union (#198): `ConstantMassRate` (a bare number is shorthand for it) or `MassRateSchedule` (`times`, `values`, linear between, flat outside). `SystemBCIteration` sets each sync interval's rate to the scheme's `mean_over(t_start, t_end)`.
- An opt app (`OptApp` in `pymoo_api.py`) builds its decision variables with `param_factory(bounds)`, which sees only the bounds, not the command line. Each `ParamSpec` has a picklable `apply(config, value)` and `read(config)`.
- `Minimization._evaluate_one` builds the `Workflow` inside its `try`, and counts an exception in `INFEASIBLE_DESIGN_EXCEPTIONS` as an infeasible design. `ConfigError` is deliberately not in that list: from a mutated config it means a bug in an `apply`.

## Decisions

### D1: The template sets the shape, the app sets the bounds

The times of a schedule, or the degree and duration of a polynomial, come from the template's `mass_rate`; the app supplies only the flow bounds. Alternatives considered:

- A command-line flag: `param_factory` does not receive the parsed arguments, so this would change the generic `OptApp` interface for every app; and a flag tracked through `params.yaml` would duplicate what the template already holds.
- Constants in the app script: hardcoded, which is what this change is asked to avoid.

With the shape in the template, the template is also a runnable design with that shape, the app's baseline and smoke runs use it unchanged, and DVC invalidates the app's results when the shape changes (the template is already a dependency).

### D2: Schedule values are searched within the flow bounds

Each scheduled time's rate is one decision variable with the app's `mass_rate_kg_per_s` bounds. Every design is then in range at every time, and between times, since the rate is linear between them.

### D3: Polynomial in normalized time, with a stated duration

`rate(t) = Σ c_k τ^k`, `τ = t / duration`, for `t ≤ duration`, and `rate(duration)` after it. Normalizing time keeps every coefficient in kg/s: `c0` is the rate at the start, and `c_k` the size of the k-th term at `duration`. `duration` is explicit, not the run's end, so a scheme means the same in any run it is copied into. The time average over an interval is exact, from the polynomial's antiderivative.

Coefficient bounds in an app: `c0` takes the flow bounds; each `c_k`, `k ≥ 1`, takes `±(upper − lower)` of the flow bounds, so any single term can move the rate across the whole range by `duration`.

### D4: A rate that is not positive is an infeasible design, not a config error

A polynomial within its coefficient bounds can still dip to zero or below between its ends. `Workflow` checks the polynomial's minimum over `[0, min(duration, end)]` exactly (its value at both ends and at every real root of its derivative in between) and raises `MassRateError` if it is not positive. `MassRateError` is a `TangoError`, not a `ConfigError`, and is listed in `INFEASIBLE_DESIGN_EXCEPTIONS`, so a search discards the design and continues, while a hand-written config still fails clearly. A schedule cannot be non-positive: its values are validated positive.

A rate above the app's upper flow bound between the ends is not rejected: it is a valid run, and the physics (fracking, saturation, pump power) judges it.

### D5: Results name each variable by what it is

Schedule variables are named `mass_rate_<years>y_kg_per_s` (e.g. `mass_rate_5y_kg_per_s`, years to 3 significant figures), and polynomial ones `mass_rate_c<k>_kg_per_s`, so a results column reads without the template at hand.

## Risks

- More decision variables need a larger population or more generations to converge; five scheduled rates add four to `opt_hydro_sf_electric`'s seven. The first Euler run's convergence decides whether its `params.yaml` needs raising.
- A polynomial's infeasible designs (a dip below zero) cost an evaluation each; with the bounds of D3 they are expected to be a minority.
