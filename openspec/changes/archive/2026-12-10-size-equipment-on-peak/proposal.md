# Proposal

## Why

Surface equipment was priced on its time-weighted mean load over the run (`SizingBasis.AVERAGE`, the only basis `add-component-costs` defined). A plant whose output falls over time paid for a turbine smaller than the one it runs in its first years: `hydro_sf_electric`'s turbine holds about 8.5 MW for three years and averages about a third of that. That lowers LCOE most for designs that produce fast and decline, and it shapes what the optimizers pick (#55, #78, #183). Equipment has to handle the largest load it meets.

## What Changes

- `SizingBasis` gains `PEAK`: the value of largest magnitude over a component's accepted steps, with its sign kept (TESPy reports a turbine's output as negative power). The sizing accumulators track it on every accepted step, so it does not depend on `save_interval`.
- The economic config gains `sizing_basis`, defaulting to `peak`; `average` restores the old sizing.
- Only capital cost follows the basis. Parasitic power (downhole pumps, cooling fans) and the plant's net output are energy over the run, so they stay averaged whatever the basis: the economic component asks for every component's cost items on the sizing basis for CAPEX, and on the average for parasitic power.
- Every template's golden LCOE is re-captured on the peak basis. Re-priced on the average, every template reproduces its previous golden exactly.

## Impact

- Capability: `component-costs`.
- Code: `core/costs.py`, `components/economic/doublet.py`, `components/surface/graph.py`, `components/well/base.py`.
- Results: plant CAPEX and LCOE rise for every template whose output varies, by up to 24% (`EGS_electric`).
- Not in this change: capping a short transient peak, for example an AGS loop's first weeks once fine early steps are used (#55's open question).
