# Proposal

## Why

FlexGEO's integration target for the end of January 2027 is a coupled run in which TANGO's subsurface and plant work together with the district-heating side. The district-heating side is TU Wien's multi-year model (`dh-multiyear`, Nirav Patel, [nirav0906/dh-multiyear-revorc-htbtes](https://github.com/nirav0906/dh-multiyear-revorc-htbtes)): a Pyomo MILP that, for each milestone year (2025, 2030, …), decides which capacities to build and, hour by hour on representative days, how the brine's heat is used: direct use, the reversible ORC / heat pump (RevORC) in ORC or heat-pump mode, HT-BTES storage, or the boiler.

The two models need each other's results:

- The MILP needs the brine conditions the reservoir delivers in each milestone year (flow, production temperature, pressure, minimum injection temperature), which TANGO computes and which fall as the reservoir cools.
- TANGO needs what the MILP decides: the reinjection temperature per hour (it drives the reservoir's cooling), the RevORC mode per hour (agreed on 2026-12-07: the MILP decides it, see `add-revorc-coupling` D5), and the heat and power produced.

The package side was agreed with its author in `prepare-for-tango-coupling` (in the model's repository, merged 2026-12-11), following `add-external-model-integration`. The model is now an installable package with regression tests and CI; per-milestone brine conditions and network temperatures, and the hourly reinjection temperature, were added by the author (his PRs #6–#8); its outputs are documented in `docs/output_contract.md`. This change covers the TANGO side.

## What Changes

- A new kind of external model next to `subsurface-loop` and `surface-plant` (`add-external-model-wrapper-base`, #207): a **dispatch model**, which plans a whole system over a horizon of milestone years in one call, rather than one component per time step.
- A coupling loop between TANGO's run and the dispatch model, alternating until the brine conditions per milestone settle: TANGO's subsurface gives the brine per milestone; the dispatch model gives the hourly dispatch, the RevORC mode schedule and the reinjection temperature; TANGO's injection uses that temperature.
- The RevORC component (`add-revorc-coupling`) takes its mode schedule and representative days from the dispatch model when one is coupled.
- One owner per cost: the dispatch model's investment in district-heating equipment, and TANGO's components' cost items, without counting the RevORC plant twice.

### Non-goals

- Changing the MILP or its formulation. Requests to its author go through `prepare-for-tango-coupling`.
- Optimizing hourly dispatch with `pymoo_api`. Settled on 2026-12-07: the MILP decides the dispatch; `pymoo_api` varies at most a few design variables around it.
- The full-year formulation inside the loop. The author recommends representative days for anything run repeatedly, and the full year only as a reference check of a final design.
- HT-BTES cases inside the loop for the first version: about 20 minutes per solve with HiGHS.
- Year-by-year discounting of the dispatch model's investment path in TANGO's economics; deferred in `add-component-costs` D8.

## Capabilities

### New Capabilities

- `dh-dispatch-coupling`: coupling a multi-year district-heating dispatch model to a TANGO run, exchanging brine conditions per milestone and hourly dispatch on representative days, until they settle.

### Modified Capabilities

None yet. `add-revorc-coupling` (#158) gains a schedule source; that change records it.

## Impact

- New contract kind in the module SDK (`packages/tango-module-sdk`, #207): `dispatch`, with its OpenAPI file, conformance check and in-process adapter.
- New code: a dispatch coupling in the workflow layer (the loop and the mapping between milestones and TANGO's time grid), and an adapter in the model's own repository that implements the contract.
- `add-revorc-coupling` (#158): mode schedule and representative days from the dispatch model.
- `pyproject.toml`: a `dh-multiyear` dependency group pinned to the author's release; HiGHS (`highspy`), Pyomo and tsam 3 come with it.
- Depends on `add-external-model-integration` (#159), `add-external-model-wrapper-base` (#207) and the library interface in the model's repository (item 5 of `prepare-for-tango-coupling`).
