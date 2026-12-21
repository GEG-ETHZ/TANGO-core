# Design

## Context

The dispatch model (`dh-multiyear`), as merged on 2026-12-11 (`v1.0-paper2` tags the paper state before these changes):

- `run_rd.py` builds and solves the representative-day MILP for all milestone years at once; capacities carry over between milestones (an investment path), so the years are coupled inside the MILP. `DistrictHeatingModel` (`build`, `solve`, `get_results`, `compute_lcoh`) is the core; the geothermal (SAPHEA) and RevORC blocks are added after `build()` by functions in `run_rd.py`. Settings come from environment variables and two workbooks.
- Inputs that TANGO influences: per milestone year, brine mass flow, production temperature, minimum injection temperature and pressure (`Geothermal Resource` sheet, one column per year, single value as fallback); hourly supply and return temperatures per year (`supply_temp_<year>`, `return_temp_<year>`).
- Outputs (`docs/output_contract.md`): per milestone, `rep_dispatch_<year>.csv` with one row per representative day and hour, `weight_days`, heat per technology, `revORC_mode` (0 off, 1 ORC, 2 HP, 3 both), `revORC_ORC_modules`, `revORC_HP_modules`, `ORC_electricity_MW`, `Brine_heat_MW` and `T_reinjection_C`; capacities, costs and LCOH in the workbook. The representative-day table balances exactly; the reconstructed 8,760 h does not.
- Run time with HiGHS: about 1 s for the base case at 4 representative days, about 20 minutes with HT-BTES. Gurobi stays selectable.
- The model has no library interface yet: results are files. Item 5 of `prepare-for-tango-coupling` (build a case, solve, read results as data) is ours to draft.

TANGO, today:

- One run steps the subsurface, wells and surface over the project lifetime on per-subsystem grids (#150); mass rate is constant or follows a schedule (#198).
- External models plug in through module contracts (#207): `subsurface-loop` (trial and commit per step) and `surface-plant` (a batch of operating points per call, stateless). Neither fits a model that plans many years of a whole system in one solve.
- RevORC (`add-revorc-coupling`, #158) takes its mode per representative hour from a config schedule, "the interface the dispatch coupling later fills" (D5), and its representative days are one per month (D6).

## Goals / Non-Goals

**Goals:**

- A TANGO run can include the dispatch model, so that the reservoir's cooling and the district-heating dispatch are consistent with each other.
- The dispatch model stays the author's: TANGO depends on its release and calls it through a contract, never on a copy.
- The first version works with the base cases (representative days, no HT-BTES) within the January target, and leaves room for the rest.

**Non-Goals:** see `proposal.md`.

## Decisions

### D1: A third contract kind, `dispatch`

A dispatch model is called once per coupling iteration for the whole horizon, not per time step: its milestones share an investment path, so solving them one at a time would change the model. Neither `subsurface-loop` (stepwise, stateful) nor `surface-plant` (one unit, stateless points) describes that. The SDK gains a `dispatch` contract:

- `describe`: the milestone years, the inputs it needs per milestone (brine mass flow, production temperature, minimum injection temperature, pressure; optional network temperatures), and the outputs it returns.
- `solve(horizon)`: inputs per milestone in, results per milestone out, in SI units. Results per milestone: the representative periods (each with its weight in days and its hours), and per hour the reinjection temperature, the brine heat drawn, the RevORC mode and module counts, net electric power and heat per technology; plus capacities and cost items per milestone.
- Stateless between calls (`TrialMode.STATELESS`, as `surface-plant`).

The adapter that implements it lives in the model's repository, as the RAFT module does (#207), on top of the library interface (item 5 of the package-side change). In process is the default, since its dependencies fit TANGO's ranges; REST stays available, for example to run Gurobi on another machine.

Alternative considered: driving the model through its files and environment variables from TANGO. Rejected: it ties TANGO to file names and run-folder conventions that the author has to keep stable for us, and it is what the library interface replaces.

### D2: A fixed-point loop over the whole run

The two models are coupled in both directions over decades, so they alternate:

1. TANGO runs with an assumed injection: the first iteration uses the minimum injection temperature (`T_inject_min`), the coldest the dispatch can return.
2. From that run, TANGO computes the brine conditions per milestone year (D3) and calls `solve`.
3. TANGO reruns with the dispatch model's hourly reinjection temperature and RevORC schedule (D4, D5).
4. Repeat from 2 until the production temperature of every milestone changes by less than a tolerance (default 0.1 K), or a maximum number of iterations (default 5) is reached, which raises a convergence error naming the milestones that did not settle.

Each iteration costs one TANGO run plus one dispatch solve (about 1 s for the base case). The loop belongs in the workflow layer, around a run, not inside `SystemBCIteration`, which converges one step.

Alternative considered: one-way coupling only (TANGO's brine into the dispatch model, results recorded, nothing fed back). It is the first deliverable on the way (task 4.1) and useful by itself, but it leaves the reinjection temperature inconsistent with the dispatch, which is the reason to couple at all.

### D3: Brine conditions per milestone

For milestone year Y, TANGO passes the time-weighted mean over the period that Y stands for (from Y to the next milestone, or to the end of the run for the last one) of: production mass rate, production temperature and pressure at the production wellhead. The minimum injection temperature is a config value, passed unchanged. Network supply and return temperatures, if TANGO's config sets them per milestone, are passed too; otherwise the dispatch model uses its own.

Which period a milestone stands for is open (question 2): the mean over the following period is consistent with how the MILP treats a milestone as representative of its period, but the author should confirm.

### D4: Reinjection temperature back into TANGO

The dispatch model returns `T_reinjection_C` per representative hour, with `weight_days` per representative day. TANGO's injection takes, for each step, the flow-weighted mean reinjection temperature over the representative hours of the milestone period the step falls in, weighted by days. Steps finer than a year (#150) use the hours of the months they cover, if the representative periods carry their calendar months, and the yearly mean otherwise.

### D5: RevORC's mode schedule and representative days come from the dispatch model

When a dispatch model is coupled, the RevORC surface (`add-revorc-coupling`) takes its representative days, their weights and its mode per hour from the dispatch results instead of the config: `revORC_mode` 1 is `orc`, 2 is `hp`, 0 is `off`, and 3 (both, modules split within the hour) evaluates the ORC and heat-pump module counts separately and adds the results. The one-hour OFF rule between heat-pump and ORC operation (RevORCHP-SM v1.0.2) is checked on the schedule received; a violation is an error naming the hour, and is reported to the dispatch model's author rather than patched.

This replaces RevORC's one-day-per-month representative days (D6 of that change) when a dispatch model is coupled, so both models evaluate the same hours.

### D6: Costs: one owner each

The dispatch model costs the district-heating system it builds (boiler, HTHP, storage, RevORC modules, the network side); TANGO's components cost the wells, the reservoir and the surface equipment they model. The RevORC plant would be counted twice. Proposal: when a dispatch model is coupled, the RevORC surface reports no plant CAPEX of its own, and the dispatch model's cost items enter TANGO's economics as one `CostCategory.SURFACE_PLANT` item per milestone, taken as an annuity until year-dated costs exist (`add-component-costs` D8). The economics then report LCOE or LCOH for the whole system. Open question 3.

### D7: Checks at the interface only

As for every external model (`add-external-model-integration`): TANGO checks the inputs against the ranges the model declares, and the results for what TANGO relies on (finite numbers; reinjection temperature between `T_inject_min` and the production temperature; every representative day's weight positive and the weights summing to the days of the year; mode codes known). An infeasible or unsolved MILP is an error naming the milestone and the solver status, not a zero result.

## Risks / Trade-offs

- **Run time.** Each iteration is a full TANGO run. With the base case's 1 s solves, TANGO's run dominates. HT-BTES cases (about 20 minutes per solve) are out of the loop for now.
- **Convergence.** The production temperature responds slowly to the reinjection temperature, so few iterations should do, but nothing guarantees it. The maximum and the error make a non-converging case visible.
- **Two sets of representative days.** Until RevORC follows the dispatch model's days (D5), the two models would evaluate different hours. D5 removes that.
- **The library interface does not exist yet.** It is the first task and blocks the adapter.
- **Shared RevORC surrogate.** The dispatch model still uses an older copy of NTUA's surrogates; the author agreed to switch to RevORCHP-SM on a coupling branch. Until then the two models describe the RevORC plant differently.

## Open Questions

For the dispatch model's author:

1. Can the library interface (item 5 of `prepare-for-tango-coupling`) take the brine conditions per milestone as arguments, rather than through the workbook, and return the tables of `docs/output_contract.md` as data?
2. Which period should a milestone's brine conditions represent: the following five years, the surrounding period, or the milestone year itself (D3)?
3. Should the RevORC plant's cost stay in the MILP's objective when TANGO couples it, with TANGO dropping its own (D6), or the reverse?
4. Do the representative days carry their calendar months, so TANGO can map them to sub-annual steps (D4)?
5. When will the model use RevORCHP-SM (portable build, v1.0.2 or later) instead of its own copy?

For TANGO:

6. Does a dispatch model belong in #207's SDK as a third kind, or as a workflow-level coupling outside the module system?
7. Which LCOE or LCOH does TANGO report for a coupled run: the whole system's, or the geothermal part's with the district heating as a separate result?
8. Does the loop (D2) need a damping factor on the reinjection temperature if plain iteration oscillates?
