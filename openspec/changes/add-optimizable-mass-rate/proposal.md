# Proposal

## Why

#55 asks for a mass flow rate that changes over a run, and for the optimizer to shape it. The first part, a schedule given in the config (`sim_config.mass_rate: {scheme: schedule, times, values}`), is in #198. The opt apps still search one constant rate, so they can't find out whether, for example, producing gently at first and harder later, or the reverse, gives a cheaper or longer-lived plant. With equipment now sized on its peak load (#197), the shape of the flow over a run directly trades capital cost against energy.

The optimizer needs a few decision variables for the whole shape, not one per time step. Two forms are wanted:

- **Rates at a few times**, linear between them. Each variable is a physical flow at a known time, with the app's flow bounds, so every design stays in range.
- **A polynomial in time**, smooth over the run, with a handful of coefficients.

Which times, or which degree, must be configurable, not hardcoded in an app.

## What Changes

- `sim_config.mass_rate` gains a third scheme, `polynomial`: `{scheme: polynomial, coefficients: [c0, c1, ...], duration: <s>}`, the rate `c0 + c1·τ + c2·τ² + ...` with `τ = t / duration`, held at its value at `duration` after it. Each sync interval runs at its exact time average over the interval, as for a schedule.
- A polynomial whose rate is not positive somewhere over the run fails the run with a new `MassRateError` when the workflow is built. An optimizer counts it as an infeasible design rather than stopping.
- An opt app takes the shape of its flow from its template's `mass_rate`, so the times or degree are set in YAML that DVC already tracks:
  - a number: one decision variable, the constant rate (today's behavior);
  - a schedule: one decision variable per listed time, each the rate at that time, with the app's flow bounds;
  - a polynomial: one decision variable per coefficient.
- `opt_hydro_sf_electric` is the first app to use it: its template's `mass_rate` becomes a schedule at years 0, 5, 10, 15 and 20, every value equal to today's constant rate, so the template's results and golden are unchanged until the app is re-run.
- Each design's results report the rate at every scheduled time (or every coefficient) as its own column.

## Impact

- Capability: new `mass-rate` (the constant, schedule and polynomial schemes, and how an opt app searches them).
- Code: `core/mass_rate.py`, `core/errors.py`, `core/specs.py`, `workflows/workflow.py`, `pymoo_api.py` (`INFEASIBLE_DESIGN_EXCEPTIONS`), `applications/opt_hydro_sf_electric/`, `templates/hydro_sf_electric.yml`.
- Results: none until `opt_hydro_sf_electric` is re-run (on Euler); then its Pareto pick and golden change.
- Not in this change: the Gringarten reservoir refuses a changing rate (#198), so EGS apps keep a constant rate; other opt apps adopt a schedule one at a time; capping a short peak (#55's open question).
