# Tasks

## 1. Polynomial scheme

- [x] 1.1 Add `MassRateScheme.POLYNOMIAL` and `MassRatePolynomial` (`coefficients`, `duration`) to `core/mass_rate.py`, with `at`, an exact `mean_over`, `is_constant` and `minimum_over(t_end)`. Verify against hand-computed values, including intervals past `duration`.
- [x] 1.2 Add `MassRateError` (`core/errors.py`); raise it from `Workflow` when a polynomial's rate is not positive over the run. Add it to `INFEASIBLE_DESIGN_EXCEPTIONS` and to `docs/reference/errors.md`. Verify a dip below zero raises it and a hand-written config reports it clearly.
- [x] 1.3 Verify a constant-valued polynomial runs the same as the number, and that a polynomial round-trips through `to_dict` and YAML.

## 2. Opt app parameters from the template's shape

- [x] 2.1 In `opt_hydro_sf_electric`, build the flow's decision variables from the template's `mass_rate`: one for a number, one per time for a schedule, one per coefficient for a polynomial, with the bounds of D2 and D3 and picklable `apply`/`read`. Verify each shape's `apply` and `read` round-trip and that `smoke_bounds` brackets the template.
- [x] 2.2 Name the columns per D5 and give them labels.
- [x] 2.3 Set `templates/hydro_sf_electric.yml`'s `mass_rate` to a schedule at years 0, 5, 10, 15, 20, every value the current rate. Verify the template golden is unchanged.

## 3. Docs and checks

- [x] 3.1 Update `docs/runtime/time-stepping.md` (the polynomial scheme), the optimization guide (how an app's flow shape comes from its template), the generated config reference and `CHANGELOG.md`.
- [x] 3.2 `just check`; a `--smoke` run of `opt_hydro_sf_electric`.
- [ ] 3.3 Re-run `opt_hydro_sf_electric` on Euler (by the person), then put its Pareto pick into the template and re-capture the golden from a checked run.
