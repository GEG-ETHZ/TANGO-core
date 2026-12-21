# Design

## Context

See `proposal.md` for the motivation. The current state that shapes the approach:

- The only concrete surface component is `GraphSurface` (`components/surface/graph.py`), a TESPy network built from the config's `power_plant` nodes and edges and solved in `"design"` mode on every call. The abstract `SurfaceComponent` (`components/surface/base.py`) requires one method, `solve(inlet: Stream) -> Stream`. `Stream` carries `mass_rate`, `P` and `h` only; temperature is derived with `FluidState.with_HP`.
- The surface returns the same mass rate it receives: `SystemBCIteration._check_mass_rate_conserved` raises a `ConfigError` otherwise. `GraphSurface` sets its outlet pressure to `injection_pressure`.
- With `sim_config.injection_mode` set (every shipped example), `SystemBCIteration` re-solves the whole circuit, surface included, several times per step until the injection enthalpy converges. The surface model is therefore called several times per step, not once.
- Time steps are uniform and annual today (`num_tsteps`, `dt_years`); the surface does not use the step length. Ambient temperature is one constant, `common.surface_temperature`. There is no sub-annual profile of any kind.
- #150 (`feat/configurable-time-stepping`) changes `solve(inlet)` to `solve(inlet, step)`, lets subsystems run on their own grids, and makes every run average time-weighted.
- `DoubletEconomicComponent` reads `surface.history.net_power_W` and `net_thermal_W`, and costs the plant from `surface.power_plant["nodes"]` and `history.node_history`. A surface without TESPy nodes gets a plant CAPEX of 0.
- RAFT is the precedent for an external simulator: wrapper in `src/tango_core/external/raft_wrapper.py`, lazy import that turns `ImportError` into a `ConfigError` with install hints, uv dependency group pinned to an upstream git source, mypy override.
- TANGO already depends on `scikit-learn>=1.6,<2.0`, `pandas>=2.1,<3.0`, `numpy<2.5` and `joblib`.

The surrogate package, RevORCHP-SM 1.0.2, as first published (2026-11-10):

- Four scikit-learn models in `.joblib` files: a design model, a heat-pump off-design model, and one-stage and two-stage ORC off-design models. Three are small `MLPRegressor` networks; the one-stage ORC model is a `HistGradientBoostingRegressor` in a `MultiOutputRegressor`. The files record the scikit-learn version that wrote them (1.8.0) and refer to `numpy._core`, so they need numpy 2.
- Scripts at the repository root, not an installable package; sibling imports by bare module name; exact pins on every dependency.
- Python functions take one operating point as scalar keyword arguments and a required `model_path`, and return nested dicts with warnings as English sentences. The heat-pump model returns zero heat and power outside its supported regime and says so only in a warning sentence.
- Validity bounds (from its README): ORC brine inlet 95 to 115 °C, one-stage flow 3 to 8 kg/s and two-stage 3 to 10 kg/s per module; heat-pump brine inlet 55 to 75 °C, flow 5 to 12 kg/s, heating load 0.05 to 1 MW, sink supply 75 to 100 °C. Each module is nominally 10 kg/s and 1 MW of heat.

What the package should provide (regression tests and CI, packaging with loosened pins, docstrings, a batch interface with status values and bounds, version-free model files) was proposed to its authors in `prepare-for-tango-coupling`, an OpenSpec change in their repository, following `add-external-model-integration`. The authors implemented it themselves and tagged the result on 2026-12-14 as `v1.0.2`, "TANGO release" (commit `9f85ca681ffbf10e143378754def6ea8ce9e8474`; hand-off notes in its `docs/tango-v1.0.2.md`):

- An installable package, `revorchp-sm` (Python 3.11 or newer), with regression tests and CI on Linux and Windows.
- A portable build (`#subdirectory=portable`) with the three networks as NumPy arrays and the one-stage ORC model as ONNX. It needs only `numpy>=2`, `pandas>=2.2.2`, `threadpoolctl` and `onnxruntime>=1.20`; no scikit-learn or joblib. Its tests compare it with the `.joblib` reference at a relative tolerance of 1e-9.
- `predict_batch(hours)`: one result per row, in order, with `requested_mode` (`HP`, `ORC`, `OFF`) per row; results give `delivered_heat_W`, signed `net_electric_power_W` (positive for export), `unmet_heat_W`, `brine.outlet_temperature_C`, `brine.used_flow_kg_s`, warnings, and a `status` with `within_declared_bounds`, `within_training_bounds`, `within_fit_limits`, `extrapolated`, `violations` and `operating_status` (`active`, `partial_delivery`, `inactive`, `off`). `validity_bounds(model)` returns each model's declared envelope, training bounds and fit limits.
- `revorchp_sm.plant`: `aggregate_modules` (one hour's plant totals from per-module results) and `plant_capex_eur(installed_hp_capacity_W)`, a provisional €600,000 per MW of installed nominal heat-pump capacity in 2026 EUR, investment only.
- The detailed analytical model is not part of the release. A 1.0.3 release will retrain the models on a wider range of brine temperatures and pressures.

Checked 2026-12-14: the tag installs from Git with `#subdirectory=portable` at the stated commit; with Python 3.13, pandas 2.3.3 and numpy 2.4.6 (versions inside TANGO's ranges) its portable tests pass (46 passed, 6 skipped that need the `.joblib` reference), and the full suite passes in the authors' reference environment (152 passed, Python 3.12). This design covers only the TANGO side.

## Goals / Non-Goals

**Goals:**

- A config can select a reversible ORC / heat-pump plant as the surface, and a run produces net electric power and delivered heat over the project lifetime that the economics read.
- TANGO owns the interface: what it sends, what it reads back, and the checks on both. Nothing inside the external model is checked or changed.
- The external model can be replaced (surrogate now, detailed model later) without changing the surface component or configs beyond a backend setting.
- The intra-annual resolution is a setting, not a fixed scheme.

**Non-Goals:**

- See `proposal.md`: no detailed-model coupling, no demand-driven dispatch, no geometry sizing, no CO2.

## Decisions

### D1: A new surface variant, with all external calls in one wrapper

`RevOrcSurface(SurfaceComponent)` in `components/surface/revorc.py`, registered as `("surface", "revorc")`. It converts the inlet stream to the model's inputs, asks a backend for results, records them, and returns the outlet stream. All imports of the external package live in `external/revorc_wrapper.py`, which defines:

- `RevOrcBackend`, a protocol: `evaluate(points: OperatingPoints) -> Results`, where both are arrays over operating points (one row per representative hour), and `bounds() -> dict` with the validity bounds per input.
- `SurrogateBackend`, the RevORCHP-SM implementation.

Alternative considered: extending `GraphSurface` with a "surrogate node". Rejected: `GraphSurface` is a TESPy network solver, and a plant whose whole performance comes from an external model shares none of that machinery.

### D2: Depend only on releases the authors publish

The package goes in a uv dependency group, `revorc`, pinned to a tag or commit of the authors' repository, never to a fork branch. The import is lazy; a missing package raises a `ConfigError` naming `uv sync --group revorc`.

The group depends on the portable build of the authors' `v1.0.2` tag: `revorchp-sm @ git+https://github.com/trx09009/RevORCHP-SM-1.0.2.git@v1.0.2#subdirectory=portable`, recorded with the full commit SHA the authors supplied. Its ranges fit TANGO's: `pandas>=2.2.2` inside TANGO's `>=2.1,<3.0`, and `numpy>=2` inside `<2.5`. Two things change on TANGO's side: the lock file, which still resolves numpy 1.26.4, moves to numpy 2, and `onnxruntime` enters the `revorc` group. Raising TANGO's pandas range to 3 is no longer needed.

The portable build does not need scikit-learn, so the `scikit-learn==1.8.0` pin of the pickled models no longer reaches TANGO: TANGO keeps scikit-learn in its core dependencies, and no conflicting groups are needed. (The plan before the portable files existed was a separate `surrogate` group declared as conflicting with `revorc`, since uv resolves all groups into one lock file.)

Alternative considered: running the package in a separate environment through a subprocess. Kept as the fallback if the version conflict cannot be resolved upstream; rejected as the default because every BC iteration would pay the process round trip.

### D3: The interface

Per operating point, TANGO sends:

| Input | Source in TANGO |
|---|---|
| Brine inlet temperature | `FluidState.with_HP(inlet.h, inlet.P)`, after the surface-pipe friction drop as in `GraphSurface` |
| Brine pressure | inlet `P` after that drop |
| Brine flow available to each module (`m_brine_max_kg_s`) | inlet `mass_rate / n_modules` |
| Ambient temperature | representative-day profile (D6) |
| Minimum brine outlet temperature | config |
| Mode | schedule (D5) |
| Heating load, temperature lift, sink ΔT (heat-pump mode) | config schedule (D5) |

In the package's names (`predict_batch`, v1.0.2): `requested_mode`, `T_brine_in_C`, `p_brine_bar` (absolute), `m_brine_max_kg_s`, `T_brine_out_min_C`, `T_amb_C` and `design_expander_stage_count` (ORC), and `heating_load_W`, `temperature_lift_K` and `sink_deltaT_K` (heat pump). Unit conversions happen in the wrapper.

TANGO reads back, per module: `net_electric_power_W` (signed, positive for export, including the model's own auxiliaries), `delivered_heat_W`, `unmet_heat_W`, `brine.outlet_temperature_C` and `brine.used_flow_kg_s`, plus the model's warnings and `status`.

A module may use less than the flow available to it. The outlet stream keeps the inlet mass rate and sets `P = injection_pressure` as `GraphSurface` does. Its `h` comes from mixing, as the authors specify: the enthalpy flows of every module's used flow at its outlet temperature and of the unused (bypassed) flow at the inlet temperature are summed and divided by the total mass rate, over the step's representative hours, at that pressure. Zero-flow branches are left out. The models use a constant brine specific heat of 4,200 J/(kg·K) in their exchanger balances; the difference from TANGO's fluid model is reported at the interface (D7), not corrected.

### D4: N identical modules

The plant is `n_modules` identical nominal modules, the flow split equally between them. Extensive results (heat, power) are summed; temperatures are the same for every module. The package's `aggregate_modules` gives the same per-hour totals and is used to cross-check them in tests; allocating load and flow between modules stays TANGO's, as the authors specify. `n_modules` is a config value, or derived as the smallest count that keeps the per-module flow within the model's flow bound. Plant sizing in an optimization is the choice of `n_modules`: the off-design models describe fixed nominal hardware, and a geometry from the design model cannot be passed to them.

### D5: The dispatch model decides the mode; a schedule stands in until it is coupled

Decided 2026-11-20, refined 2026-12-07: the plant model does not decide whether the plant runs as ORC or heat pump in a given hour. Once the district-heating dispatch model (TU Wien's multi-year model, which already decides hourly how brine heat is used) is coupled, its MILP decides the mode each hour, together with direct use and storage charge and discharge. Its author confirmed this on 2026-12-07 in `prepare-for-tango-coupling`, the OpenSpec change in that model's repository. TANGO passes the dispatch model the brine and network conditions, reads the mode per hour from its results, and passes it to this component.

Until then, each representative hour has a mode (`orc`, `hp`, or `off`) from a schedule in the config, and, for `hp`, a heating load and sink temperatures. The default schedule is ORC in every hour. For heat-pump hours, the plant authors' model of a dummy thermal load can supply the load until the dispatch coupling exists. The schedule is the interface the dispatch coupling later fills, so the surface component does not change when it arrives.

The authors require at least one full OFF hour between heat-pump and ORC operation of the same module, in either direction (v1.0.2 README, "Hourly batch predictions"). TANGO checks this when the schedule is built: across consecutive hours, across steps, and across the wrap-around of a representative day that repeats (a day ending in `hp` cannot start in `orc`). A schedule that breaks it raises a `ConfigError` naming the hour. The dispatch coupling must deliver schedules that respect it.

Settled 2026-12-07 (raised 2026-11-24): the hourly dispatch stays in the dispatch model's MILP. TANGO's `pymoo_api` varies at most a few design or strategy variables (for example well count or spacing, plant size, module count), with the MILP solving the dispatch inside each evaluation. This is only practical if one evaluation takes seconds: the dispatch model's base case does (about 1 s), its HT-BTES case (about 20 minutes) does not, and the detailed RevORC model (6 to 22 minutes per simulated year) stays out of the optimization loop (D10). The dispatch model uses its own representative days (clustered and weighted), which differ from this component's one day per month (D6); aligning the two is part of the dispatch coupling's own change.

### D6: Representative days inside each step

For each step, the component evaluates the representative hours that fall in that step: by default 12 representative days (one per month) of 24 hours, about 288 operating points per simulated year, from a monthly-hourly ambient temperature profile in the config. Results are weighted by the time each representative hour stands for (days in its month). The inlet stream is held over the step, matching the `hold` sync rule of #150.

This is one way of resolving the year, local to the component, chosen because it works on today's annual steps and on #150's grids alike. With #150, the step's `TimeStep` tells the component which representative hours the step covers. Sub-annual time stepping is being built in #150. If #150 (or a follow-up) adds a grid scheme for representative periods that every component can use, the surface uses that scheme instead of resolving the year itself, and this decision is reduced to the ambient profile and the mode schedule.

All points of a step go to the backend in one `evaluate` call, which `SurrogateBackend` maps to one `predict_batch` call. Measured 2026-12-14 with the portable build (Python 3.13, a laptop): 288 ORC hours in 1.8 s, 288 heat-pump hours in 0.4 s. With several BC iterations per step and 25 steps, an all-ORC run spends a few minutes in the surrogate; whether an optimizer needs caching on exact inputs is decided from the spike (task 1.2).

### D7: Checks at the interface only

Before calling the backend, the wrapper checks every input against the backend's bounds. `out_of_range: error` (the default) raises a `SurfaceModelDomainError` naming the input, its value and the bound; in an optimization that marks the candidate infeasible. `out_of_range: warn` records the point and calls the model anyway, for exploratory runs. `out_of_range: fallback` evaluates the point with the detailed model instead (D10), as the authors suggested on 2026-11-18; the point is recorded as evaluated by the fallback. Inputs are never clipped.

The wrapper reads the bounds from the package's `validity_bounds` and the per-point `status`: `within_declared_bounds` drives the `out_of_range` policy; `within_training_bounds`, `extrapolated` and `violations` are recorded. The package passes out-of-range numeric inputs through to the predictor and flags them, so the decision stays TANGO's.

After the call, the wrapper checks only what TANGO relies on: finite numbers, a brine outlet temperature not below the minimum TANGO sent, and the operating status (`inactive` or `partial_delivery` with `unmet_heat_W`). For ORC, whether the machine runs is read from `orc_prediction_active`, not `orc_active_probability`, which the released classifiers always return as 1.0. A heat-pump point that the model reports as outside its supported regime is an error under `error`, never a silent zero. The model's warning sentences are recorded in the history as they are.

### D8: The plant is costed per module, by the surface component itself

The surrogate gives no equipment breakdown, so the plant is costed per installed module.

Where that cost is computed depends on #17, which proposes that each component report its own costs (start-up capital, yearly cost, cost per period) instead of one economic component reading every other component's internals after the run. Today `DoubletEconomicComponent` reaches into `GraphSurface`'s TESPy nodes and node history, and gives any other surface a plant CAPEX of 0. Adding a `RevOrcSurface` branch to that reader would add a second surface type to the code #17 wants to remove.

The plant's authors will provide cost models for it (agreed 2026-11-20). `add-component-costs` (#17) lands before this change (decided 2026-12-07, open question 11), so `RevOrcSurface` implements its cost interface directly and `DoubletEconomicComponent` needs no change:

- The authors delivered their cost model with v1.0.2: `plant_capex_eur(installed_hp_capacity_W)`, a provisional €600,000 per MW of installed nominal heat-pump capacity in 2026 EUR, investment only, idle modules included. The wrapper calls it, so a revised figure in a later release reaches TANGO without a config change, and converts to USD with an EUR-to-USD rate in the economics config. Fixed O&M per module stays a config value until the authors give one.
- `cost_items(basis, context)` returns one item, `revorc_plant`, in `CostCategory.SURFACE_PLANT`, with `capex_usd = plant_capex_eur(n_modules × nominal capacity) × EUR-to-USD rate` and `om_basis = OmBasis.FIXED`, `fixed_om_usd_per_year = n_modules × per-module fixed O&M`. The plant's O&M is its own figure, so it is not also charged the project's O&M fraction of its CAPEX. A surface pipe, if the component models one, is a second item in `CostCategory.SURFACE_PIPE`.
- `net_output(basis)` returns the run-mean net electric power and delivered heat, from the quantities `_sizing_quantities()` reports each step, so the economics never read the surface's history.
- `drilling_quantities()` returns `[]`: the wells report their own drilling.
- `startup_friction_loss_Pa()` returns the gathering pipe's friction on the first step, or 0 if the component models no pipe, since the surrogate reports no pressure drops. It is read only when no component starts the flow; the RevORC templates are pumped doublets, whose production-well pump starts it. The related questions of sizing over time (#78, #55) and costing two products (#96) are owned by those issues; this change uses whatever they decide.

### D9: Water and brine only

The surrogate was trained on brine. A config whose geofluid is not water or brine raises a `ConfigError`.

### D10: The detailed model verifies; the surrogate iterates

Received 2026-12-21 from the authors as a zip ("vopt_1_1", 14 December 2026), not in their public repository: they keep it off GitHub until a paper on it is published, and it has no license file yet. TANGO therefore never commits, vendors or publishes it; the analytical backend loads it from a local path or a repository the authors share privately, and tests that need it are skipped when it is absent, as RAFT's are.

What it provides: `AnalyticalModel.from_hardware().predict_batch(rows)` with the same hourly rows and result structure as the surrogate's `predict_batch` (v1.0.2), so `SurrogateBackend` and an `AnalyticalBackend` share D3's mapping. Results differ in what they flag: the analytical model has no fitted envelope, so its training, fit and extrapolation flags are null; it reports `solver_reason_code` (for example `below_minimum_orc_load`) and raises `SolverConvergenceError`, `WaterPropertyRangeError` or `WaterPhaseError`, which the wrapper maps to TANGO errors (D7). An ORC point below 65% of the installed evaporator duty is `inactive`, a cutoff the surrogate does not apply.

As delivered, it pins `CoolProp==7.2.0`, `pandas==3.0.2`, `numpy==2.4.4` and `scipy==1.17.1`, and is a folder of modules loaded by adding it to `sys.path`, not an installable package. CoolProp 7.2.0 conflicts with TANGO's `coolprop==6.8.0` and pandas 3 with TANGO's `<3.0`. Asked of the authors: ranges instead of exact pins, and a package. Independently of that, it runs in its own environment as a separate-process module (#207's `surface-plant` contract), which keeps its pins out of TANGO's lock.

Checked 2026-12-21 on macOS with Python 3.12 and its pins: all file hashes match its manifest; 23 of its 24 tests pass (one compares a water table for exact equality and differs by 5.7e-14 in 1 of 400 values from the Windows reference; a tolerance is asked of the authors); its seven-row example reproduces the published values. Timings on a laptop: about 0.7 s per ORC hour and 0.04 s per heat-pump hour.

Against the surrogate v1.0.2 on the same rows (surrogate relative to analytical): heat-pump electricity −16.8%; ORC net power +97% to +837%; one ORC point active in the surrogate and inactive (below the minimum load) in the analytical model. The authors expect this until the surrogate is retrained on the corrected analytical model, planned for the following days. Until then, surrogate results are not RevORC performance figures.

The authors' answers of 2026-11-18: the detailed model is Python, uses CoolProp, accepts batches of hourly inputs, and can size the hardware for given conditions within the machine limits. Indicative timings on the author's PC: about 50 s for the design procedure, 0.04 to 0.6 s per hourly heat-pump point, 1.2 to 4.5 s per hourly ORC point. Linux compatibility is not yet verified.

At 288 representative hours per step, one ORC evaluation of a step takes 6 to 22 minutes at the 2026-11-18 timings, or about 3.5 minutes at the 2026-12-21 measurement. Inside the BC iteration (several evaluations per step) a 25-year run would take roughly 12 to 45 hours, too slow for an optimizer. Called once per step it takes 2.4 to 9 hours, or about 0.3 to 1.1 hours spread over 8 cores; with the surface on a 5-year grid (#150), 0.5 to 1.8 hours.

So both backends have a role: the surrogate converges the BC iteration and runs inside optimizations; the detailed model re-evaluates a converged run once per step (or per surface step on a coarser grid) to verify a chosen design, and evaluates points outside the surrogate's training domain (D7). Whether the detailed model's sizing replaces the identical-module assumption (D4) for final designs is decided with the authors.

TANGO pins `coolprop==6.8.0`; the detailed model's CoolProp version must be agreed with the authors along with its other pins.

## Risks / Trade-offs

- **Run time.** About 288 points per step, times the BC iterations per step, times 25 steps, times an optimizer's evaluations. Single-point calls build a pandas frame each time. Mitigation: measure in the spike; batch API upstream; cache on exact inputs if iterations repeat them.
- **Domain coverage.** TANGO's wells can deliver brine outside 95 to 115 °C (ORC) or 55 to 75 °C (heat pump), or more than 8 kg/s per one-stage module. Under the default policy those runs fail rather than extrapolate. That is intended; the open questions ask the authors whether the domain can be widened.
- **Dependency drift.** Resolved by the portable build: no scikit-learn or joblib, ranges that fit TANGO's. `onnxruntime` is a new dependency for RevORC users.
- **Surrogate accuracy.** The v1.0.2 surrogate predates the analytical model's corrections and differs from it by up to several times in ORC power (D10). Retraining is planned; TANGO checks the retrained release against the analytical backend on shared rows before using surrogate results as plant performance.
- **Confidential detailed model.** It cannot be a public dependency or run in CI until the authors publish it (D10).
- **Provisional numbers.** The plant CAPEX is provisional, and 1.0.3 will retrain the models on a wider domain; both arrive as new tags that TANGO's pin moves to.

## Open Questions

For the model's authors:

1. Answered 2026-12-21: delivered privately with the surrogate's interface (D10). Still open: license or terms of use until publication, a private repository instead of zip files, version ranges instead of exact pins (CoolProp 7.2.0 against TANGO's 6.8.0), packaging, Linux support, and when the retrained surrogate follows.
2. Answered 2026-12-14: the portable build requires `numpy>=2` and `pandas>=2.2.2`; checked with pandas 2.3.3 and numpy 2.4.6 (D2).
3. Answered 2026-11-20: TANGO decides, informed by the dispatch model once coupled; a dummy thermal load from the authors stands in until then (D5).
4. Answered 2026-11-18: flag, do not clip; use the detailed model as fallback where possible (D7, D10). Domain: release 1.0.3 will widen the brine temperature and pressure ranges, keeping the per-module maximum flow.
5. Is summing identical modules valid for plants of several MW?
6. Answered 2026-12-14: `plant_capex_eur`, €600,000 per MW of installed heat-pump capacity, 2026 EUR, investment only (D8). Still open: fixed O&M.
7. Answered 2026-12-14: a constant brine specific heat of 4,200 J/(kg·K) in the exchanger balances (D3).

For TANGO:

8. #150 merged on 2026-11-18, so the component uses `solve(inlet, step)`. Still open: do representative periods belong in #150's grid schemes (D6)?
9. With both electricity and heat as products, which `MainProduct` applies, or does a reversible plant need a combined metric? Decided in #96.
10. Where does the monthly-hourly ambient profile come from for each FlexGEO site?
11. Resolved 2026-12-07: `add-component-costs` (#17) lands before this change, so `RevOrcSurface` implements `cost_items` directly and there is no stopgap hook (D8).
12. Which EUR-to-USD rate, and for which year, does the economics config use for the plant CAPEX (D8)?
