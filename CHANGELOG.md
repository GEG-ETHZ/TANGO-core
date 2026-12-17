# Changelog

All notable changes to TANGO are documented here.
From `1.1.0` on, version numbers follow [Effort-based Versioning (EffVer)](https://jacobtomlinson.dev/effver/): the number says how much work upgrading takes, and the **Breaking** section of each release says what to change.

## [In Development]

### Added

- **`sim_config.time_stepping`**: give a run's steps as a fixed grid (`scheme: fixed`, a `step` in seconds and a `num_steps`) or as an explicit list of step end times (`scheme: times`, in seconds). The project lifetime is where the grid ends. A list of times can resolve fast early behavior, such as the first weeks of an AGS loop, with short steps and use long steps afterwards. `num_tsteps`/`dt_years` still work, as a shorthand for one fixed grid, and give the same results as before. See [Time stepping](docs/runtime/time-stepping.md).
- **Loop modules by name**: `grouped_subsurface`'s `external` variant runs any subsurface-loop module whose package registers it under the `tango.modules` entry-point group: `module` names it and `template` names a file in the module's template folder. RAFT is the RAFT module (`tango-raft-module`), `module: raft`. A module reports how TANGO checks it: its mass tolerance, whether it represents liquid only, and its config key for each site setting.
- **The modules file, `tango_core run --modules modules.yml`** (and `validate --modules`), says per module how it runs: in TANGO's process (`run: in_process`, with its `template_dir`), on a server TANGO starts for the run and stops at the end (`run: start_server`, with `template_dir`, `command` and `port`), or on a server already running (`run: running_server`, with `url`). A config with an external module needs one. `modules/modules.yml` is the file for a source checkout.
- **One OpenAPI file per module kind**: `packages/tango-module-sdk/openapi/subsurface-loop.json` and `surface-plant.json` publish each contract, so a module can be written in any language and a client generated from it. Each is the document every server of that kind serves, under the contract's title and version; the messages carry the contract's names (`LoopTrialRequest`, `PlantEvaluateResponse`, ...). `tools/gen_openapi.py` writes them after a contract change.
- **Module conformance checks** (`tango_module_sdk.conformance`): a module's own tests call `check_subsurface_loop_module` or `check_surface_plant_module` with its entry, its template folder and a case. Each check runs the model in process, checks the rules of its kind's contract (a trial restarts from the committed state and a commit keeps the last trial; a plant names `off`, answers one result per point in order and keeps nothing between calls), then serves the model with the SDK's server in memory and expects exactly the same answers over the REST API. The RAFT and RevORC modules pass them.
- **`--module-log-level MODULE=LEVEL`** on `tango_core run` sets how much a module logs, apart from `--log-level`, in TANGO's process and on a module's server. Modules TANGO is not asked about log at `WARNING` in process.
- **Subsystems on different time grids**: `sim_config.time_stepping` can split the circuit into several subsystems, each a contiguous run of components with its own grid, for example a closed loop's wells on 6-month steps and the surface plant on 1-year steps. Streams between subsystems are passed on at the times every grid shares, by a per-edge sync rule (`hold` or `period_average`, set under `sync:` or left to the default). Each component records its own steps; `SystemBCIteration` converges the injection enthalpy once per sync interval. A component with external simulator state (RAFT) takes one step per sync interval. See [Time stepping](docs/runtime/time-stepping.md).
- **`gringarten` reservoir variant** (`GringartenReservoir`): heat extraction from `fracture_count` identical parallel fractures `fracture_spacing` apart in impermeable hot rock, after Gringarten, Witherspoon & Ohnishi (1975). Each fracture is `fracture_height` high and `well_spacing` long; the outlet temperature is the step average of the model's Laplace-space solution, inverted numerically (Abate & Whitt 1995) and superposed over every step's injection temperature, so a changing injection temperature is accounted for exactly. The pressure drop is the cubic law for flow through the fractures (hydraulic aperture `fracture_aperture`), which also sets the flow-induced fracking limit. Doublets only.
- **A plant whose produced fluid has cooled too far is shut in** rather than ending the run with an error. When a sync interval after the first solves but the plant's net heat, or its net power after every parasitic load (cooling towers, condensers and downhole pumps as well as the surface plant's pumps), is negative, and the produced fluid reaching the surface plant is cooler than in the first interval, every component goes back to its last accepted state, the remaining intervals are skipped, and `Workflow.shut_in` says when and why, with the two temperatures. A sync interval after the first that fails because a well's fluid turns two-phase (`SaturationError`), once the produced fluid of the last accepted interval is cooler than in the first, is a shut-in too: cooled CO2 approaching its critical temperature goes two-phase in the production well before its net power turns negative. Every other failure is still raised, in any interval: any other solve that fails, a pump that would have to generate power, a fluid state out of range, a fracking or cooling limit, negative output without cooling, and a config error. The economics cover the time the plant operated: `net_power_W`/`net_thermal_W` are averaged over it, LCOE repays the full CAPEX as an annuity over it (the capital recovery factor for the operating years, not the whole lifetime) and charges O&M only for those years, and the economic results gain `shut_in_time` and `operating_fraction`. The shut-in time is the start of the sync interval whose check failed, so the time the plant operated is understated by up to one interval: see [Time stepping](docs/runtime/time-stepping.md#when-a-plant-is-shut-in).

- **Heat exchangers can be costed**: every plant `HeatExchanger`, and every `SimpleHeatExchanger` that is not a cooler or condenser, reports a `heat_exchanger:<node>` cost item, priced on its heat duty or, with the node's `cost_basis: area` and `overall_heat_transfer_coefficient_W_per_m2K`, on its area. The prices are the economic config's `hx_duty_cost_usd_per_W`, `hx_area_cost_usd_per_m2` and `hx_fixed_cost_usd`, which default to 0, so no result changes until they are set.
- **`economic.startup_pump_sizing`** chooses how the pump that starts a thermosiphon's flow is sized: `first_step_friction` (the default) or `none`, and **`economic.startup_pump_power_fraction`** (default 1.0) sizes it on a share of that power, such as 0.1 for a tenth. See *Changed* for what the default does to LCOE.
- **Documentation**: new pages list every error class with the stage it occurs at ([Errors](docs/reference/errors.md)), say what repeats exactly between runs ([Reproducibility](docs/runtime/reproducibility.md)), and show where the time of a run goes ([What a run costs](docs/runtime/run-cost.md)). The architecture pages now cover the component names a circuit must use and the values a config gives once; the optimization guide covers stopping and restarting a search.
- **`tango_core.config`**: a package for logic that works on a config without building or running a workflow. It starts with `resolve_linked_quantities` and `expunge_linked_quantities`, and re-exports `ConfigError` and `TangoError`. Importing it loads no solver (no CoolProp, TESPy, numpy, or scipy), so a web server or a script that only reads or edits configs can use it cheaply. See [Config tools](docs/reference/config-tools.md).

### Changed

- **The EGS templates use the `gringarten` reservoir** (`EGS_electric.yml`, `EGS_direct_heat.yml`, `CO2_EGS_electric.yml`, `CO2_EGS_ORC_electric.yml`, `CO2_EGS_direct_heat.yml`) in place of the `lumped` reservoir's Adams et al. (2015) depletion fit, with the fracture geometry of Fervo's Project Cape design (Singh et al. 2025): 157 fractures 30 ft (9.144 m) apart, each 550 ft (167.6 m) high, and a 500 ft (152.4 m) well spacing. Their 0.12 mm hydraulic aperture is a little above the 0.10–0.11 mm implied by the fracture conductivity Fervo report for Project Red. `CO2_EGS_ORC_electric.yml`'s injection pressure is lowered from 9.0 to 8.9 MPa, which keeps its first year under the pressure-induced fracking limit. Their design points were picked by the opt apps with the `lumped` reservoir. At those points two of them failed part-way through the run, `EGS_electric` in year 8 (its `condensate_pump` would have to generate power) and `CO2_EGS_electric` in year 16 (the produced CO2 nears saturation in the production well), so both are being re-optimized. Searched with the old bounds, every design on both apps' Pareto fronts was shut in early (`EGS_electric` after 4–6 of 20 years at up to 200 kg/s, `CO2_EGS_electric` after 11 of 25 at its 200 kg/s cap): with the LCOE an annuity over the years a plant runs, producing the heat fast and stopping early costs least. Both apps now cap the mass rate at rates reported for real wells (120 kg/s for water, 150 kg/s for CO2), search well diameters of 0.15–0.2 m (7 in. casing, as Fervo drill, and high-rate CO2 storage wells), and count a design shut in before 3 years as infeasible (`--min-operating-years`), with the operating years in each design's results. Re-run with those bounds, every design runs 7–9 years (`EGS_electric`) or 15–19 (`CO2_EGS_electric`), and the templates take each front's pick: `EGS_electric` 99.74 kg/s (was 147) with 0.2 m wells at 2.59 MPa injection pressure, LCOE 1.020 → 0.355, shut in after 8 of its 20 years; `CO2_EGS_electric` 112 kg/s (was 171) with 0.2 m wells, injecting at its 5.87 MPa condensing pressure (was 6.56 MPa), LCOE 0.371 → 0.305, shut in after 17 of its 25 years when the cooled CO2 turns two-phase in the production well. The other three EGS templates are not re-optimized, and their LCOEs change: `CO2_EGS_ORC_electric` 1.323 → 0.771 (shut in after 19 of 25 years), `EGS_direct_heat` 0.0922 → 0.0551, `CO2_EGS_direct_heat` 0.280 → 0.148. Hydrothermal and CPG templates keep `lumped` and are unchanged.
- `hydro_sf_electric.yml` and `hydro_df_electric.yml` are shut in after 13 and 12 of their 20 years, once the downhole pump and cooling towers take more power than the plant makes: with the LCOE an annuity over those years, their LCOEs change from 0.4719 to 0.3490 and from 0.4236 to 0.2994. Before, the years at a loss were run and counted.
- **Each component reports its own costs.** The wells, reservoir and surface plant each report their equipment as cost items and their drilled sections as quantities; the economic component prices the drilling, adds permitting and exploration, and computes OPEX and LCOE. This alone changes no result. A component that is not a TESPy network, such as a future RevORC plant, can now be costed without editing the economic component. See [Economics](docs/components/economics.md).
- **A `PumpOrValve` is costed as a pump**, sized on the larger of its mean power while pumping and the power it needs to start the flow against the loop's friction at the first step (unless a production-well pump starts the flow). Before, it added power to the plant's load but no capital cost. LCOE rises in 14 templates:

  | Template | LCOE change |
  |---|---|
  | `CPG_direct_heat`, `CPG_electric` | +5.9%, +5.2% |
  | `hydro_ORC_electric` | +1.5% |
  | `CO2_EGS_electric`, `CO2_EGS_ORC_electric`, `CO2_EGS_direct_heat` | +1.5%, +1.4%, +1.3% |
  | `CO2_AGS_direct_heat` | +0.9% |
  | `AGS_ORC_electric`, `CO2_AGS_ORC_electric`, `CO2_AGS_electric`, `hydro_direct_heat`, `AGS_ORC_electric_grouped_subsurface`, `AGS_ORC_electric_raft`, `AGS_direct_heat` | +0.02% to +0.1% |

  The startup sizing is conservative on purpose: it pushes the full design flow against the loop's friction, although a slower flow often carries itself on far less power. In `CPG_electric` it gives a 453 kW pump, where 10% of the design flow, which still carries itself, would need 4 kW. Set `economic.startup_pump_sizing: none` to size it on running power only.
- Run averages are time-weighted: net electric and thermal power, the node duties used for plant CAPEX, and downhole pump power each weight a step by its length, so LCOE and the opt apps' mean-power objectives are right on uneven steps. On an even grid the results are unchanged.
- Each component records the step behind every history entry in a new `time_history` (`t_start` and `dt`, in seconds).

### Deprecated

- Importing from `tango_core.workflows.linked_quantities` still works but warns with a `DeprecationWarning`; import the two functions from `tango_core.config` instead. The old path will be removed in a later release.

### Breaking

- `grouped_subsurface`'s `raft` variant is the `external` variant. Replace `variant: raft` and its `raft:` block with `variant: external`, `module: raft` and `template: config_example_AGS_coupled_single.yaml` (the former `raft.template`'s file name), and run with `--modules modules/modules.yml`. `--log-level DEBUG` no longer turns RAFT's own output on; use `--module-log-level raft=DEBUG`. In `results.yml`, the model's records are under `loop_model:` in place of `raft:`; the CSV columns keep their names.
- RAFT's template and mesh are the RAFT module's: they moved from `templates/raft/` to `modules/raft/templates/`. `tango_core init` still copies a runnable RAFT case: it copies them to `modules/raft/templates/`, with the modules file `modules/modules.yml`; run the example with `--modules modules/modules.yml`. `tango-raft-serve` takes the folder (`--template-dir`) in place of one file (`--template`); each session names the template.
- Pump and turbine efficiencies must be strictly between 0 and 1: a surface node's `efficiency` outside that range raises `ConfigError` when the plant is built, and a production well's `pump_efficiency` outside it raises when the config loads. An efficiency of 1 describes an ideal machine, which understates parasitic power. A production well with a pump that leaves out `pump_efficiency` now gets **0.55** (the overall downhole pump string efficiency the templates already use) instead of 1.0, so its pump power and LCOE rise. Set `pump_efficiency` explicitly to keep a different value. No template changes results.
- The per-step results CSV (`<stem>.smry.csv`) has one row per step end time, with a `time [s]` column in place of `timestep [-]` and `year [yr]` (which gave each step's start in years). Each component's values sit in the rows of its own step ends, so components on different grids, or with different `save_interval`s, line up by time. The phase-diagram slider is labeled the same way.
- A run whose net output turns negative after its first sync interval, once the produced fluid has cooled, no longer raises `NegativeNetPowerError`/`NegativeNetThermalError`: it completes, with `Workflow.shut_in` set. Net power is checked after every parasitic load, so a plant whose surface plant still makes power but whose downhole pump and cooling towers take more is shut in too, or fails in its first interval, where it used to run. The same holds for a well turning two-phase after the first interval once the produced fluid has cooled, which used to raise `SaturationError`. In an opt app such a design is now feasible, its LCOE an annuity over the years it operated, where it used to be discarded as infeasible.
- For code that builds reservoirs directly: `thickness`, `permeability` and `porosity` are fields of `LumpedReservoir`, no longer of every `ReservoirComponent`, and a `ReservoirComponent` subclass must implement `fracking_flow_threshold`, the flow-induced fracking limit `SystemBCIteration` checks.
- A `PumpOrValve` node that must be sized to start the flow needs an `efficiency`; without one, the run raises `ConfigError` naming the node. Every template gives one. Alternatively set `economic.startup_pump_sizing: none`.
- A surface with `record_node_detail: false` raises `ConfigError` when it is costed, instead of reporting a plant CAPEX of 0. No template turns it off.
- For code that defines components: every flow component must implement `cost_items`, `drilling_quantities`, `startup_friction_loss_Pa` and `_sizing_quantities` (the base classes raise `NotImplementedError`), and every surface `net_output`. `EconomicComponent.solve()` is `solve(components, lifetime, *, operating_fraction=1.0, shut_in_time=inf)`, and an economic component may implement `check_net_output(components)`, which the orchestrator calls on every interval before accepting it. `well_sections()`, `WellSection` and `HasWellSections` are removed; use `drilling_quantities()`.
- For code that calls components directly: `FlowComponent.solve(inlet)` is `solve(inlet, step)`, taking a `TimeStep`; components no longer have a `dt_years` field; `SystemDirect`/`SystemBCIteration` take a `TimeStepping` (from `SimConfig.time_stepping_for()`) in place of `n_tsteps`/`dt_years`; and `Orchestrator.run_timestep(t)` is `run_interval(i)`, one sync interval.

### Fixed

- **The direct-heat opt apps' mean thermal power objective is time-weighted** (`opt_AGS_direct_heat`, `opt_CO2_AGS_direct_heat`, `opt_CO2_EGS_direct_heat`, `opt_CPG_direct_heat`, `opt_EGS_direct_heat`, `opt_hydro_direct_heat`): it was a plain mean of the surface plant's per-step heat, which on uneven steps is not the run average. It is now the economics' `net_thermal_W`, the heat LCOH divides by, as the electric apps' objective is the economics' `net_power_W`. Every mean-power objective is averaged over the time the plant operated: a design shut in early is penalized only through its LCOE, the annuity over its shorter life. On an even grid the results are unchanged.
- **Costs no longer depend on `save_interval`**: with `save_interval > 1`, the means that size the plant and give the LCOE's energy were taken over the recorded steps only, and with `save_interval: None` the surface's net output was 0. They now accumulate over every accepted step. No template sets either, so no result changes.
- **Coolers and condensers that share a cooling tower are priced together**: within one `set_number`, a second cooler or condenser replaced the first instead of adding its heat duty, so the tower was undersized. A set whose nodes give different `cooling_tower_mode` or `design` values now fails when the config loads, instead of taking the first node's. No template has either case.
- **A circuit with no production well pays no production drilling**: it was charged one production-well mobilization for a well of length 0. No template has such a circuit.
- **A CO₂ plant with an open cooling tower fails when the config loads**, with a `ConfigError` that names the node and suggests `design: CLOSED`, instead of a bare `KeyError` at the end of the run.
- **`just apps` no longer fails on `opt_CPG_direct_heat`**: an opt app's `--smoke` run searched the full production bounds, where 12 designs can all land outside a small feasible region and leave an empty Pareto front. `--smoke` now narrows every decision variable to ±1% around its value in the template (`OptApp.smoke_bounds`), as the unit tests already did, so it checks the wiring, not the physics. Plotting an empty front now says that no design was feasible, in place of a numpy `zero-size array` error.
- **`just slurm` and the SLURM job scripts accept an environment with RAFT installed**: after `just setup-raft`, the up-to-date check (`uv sync --check --offline`) counted the optional `raft` group as extra packages and refused to submit with "The uv environment is out of date". The check now passes `--inexact`, so it still catches missing or outdated locked packages but ignores extra ones.
- **`tango_core run --save-dir` writes the phase diagrams of a numerical `grouped_subsurface`**: with `AGS_ORC_electric_grouped_subsurface.yml` it wrote the three data files, then stopped with `KeyError: 'injection_well'` and exit code 1. The diagram now draws each of the three well segments on its component's steps.

---

## [1.2.0] — 2026-11-09

### Added

- **`tango_core init` copies the RAFT example**: `templates/AGS_ORC_electric_raft.yml`, with RAFT's config and mesh in `templates/raft/`, now ship in the package. Add RAFT with `uv add "geg-raft @ git+https://github.com/GEG-ETHZ/RAFT@v0.2.1"` and run the example from your own project, no source checkout needed.

### Changed

- The documentation site is public and shows the public pages only.
- TANGO has a DOI, [10.5281/zenodo.23952662](https://doi.org/10.5281/zenodo.23952662): Zenodo archives every GitHub Release. `CITATION.cff` and the README carry it.

---

## [1.1.0] — 2026-11-03

First public release: tango-core is open source under Apache-2.0, and
releases go to PyPI. It completes the example coverage matrix with an
optimized design for every example config, can simulate an AGS loop's
wells and rock with RAFT (from a source checkout), moves the stream interface from temperature to
specific enthalpy, adds interactive phase diagrams, and fixes several
physics and solver bugs those diagrams exposed. Run-time guards turn
physically impossible results into typed errors, component efficiencies
are realistic and cited, and third-party licenses are a release gate.
**Breaking:** the package and command are renamed `tango_core`, and
`tango_core run` needs `--save-dir` or `--no-save`. **Results change
substantially for CO2 and closed-loop (AGS) configs**; every example config
is regoldened.

The version is 1.1.0 rather than the 2.0.0 that EffVer gives a package
rename: this is the first public release, and nobody outside GEG upgrades
from 1.0.x.

[Link to MR !68](https://gitlab.ethz.ch/geg/tango-projects/tango-core/-/merge_requests/68)

### Breaking

Configs, scripts, and workflows written for an earlier version need these
changes:

- **`auto-pressure`, `auto-flow`, and `auto-both` injection modes are
  removed**; a config that names one fails validation with a message
  saying so. Use `manual-fracking-check` and find the
  operating point with an `applications/opt_*/` search.
- **`sim_config.max_mass_rate` is rejected** as an unknown key. Drop it; it
  only served `auto-flow`.
- **`example_configs/` is now `templates/`**, in the repository, in the wheel
  (`tango_core/templates/`), and in what `tango_core init` copies.
- **The sweep apps are deleted** (`run_*_sweep`, `sweep_demo_AGS_direct_heat`),
  and the surrogate app moved to
  `applications/_on_hold/opt_hydro_df_electric_surrogate/`. Use the `opt_*`
  apps, or `Workflow` in a loop as its docstring shows.
- **Unknown surface-node keys raise `ConfigError`.** Fix the typo or remove
  the key.
- **`p0_out{N}` is now `p0_megapascals_out{N}`, in MPa.** The old key was
  passed to TESPy as bar, so its values were 10x too low; rename the key and
  give the value in MPa.
- **A linked config value that disagrees raises `ConfigError`.** Values
  derived from another one (e.g. `hydro_static_pressure`,
  `well_eff_diameter`, the injection well's length, a numerical well's
  `num_cells` with `cell_length`) must match it; drop them from the config and
  let TANGO derive them.
- **`tango_core run --save-dir` writes `<name>.results.yml`** instead of
  `<name>.yml`. Update anything that reads the old name.
- **`just slurm-fetch` needs app names or `--all`.** A bare call fetches
  nothing.
- **The package is `tango_core` and the command is `tango_core`.** Replace
  `import tango` with `import tango_core` and `tango_cli` with `tango_core`
  in scripts and notebooks; there is no alias for the old names.
- **`tango_core run` needs `--save-dir DIR` or `--no-save`.** A run with
  neither stops with an error instead of discarding its results.

### Added

- **Releases on PyPI.** `pip install tango-core` or `uv add tango-core`.
  Pushing a version tag runs
  `.github/workflows/release.yml`, which uploads the release to TestPyPI
  and then, after a maintainer approves, the same files to PyPI, using
  Trusted Publishing (no stored token). `CONTRIBUTING.md` has the steps.
- **`grouped_subsurface` component** (`type: grouped_subsurface`): an AGS
  loop's injection, horizontal and production wells grouped into one circuit
  component, configured as three segment blocks (see
  `templates/AGS_ORC_electric_grouped_subsurface.yml`); a first,
  fixed-topology step toward grouped subsystems (GitHub #102).
  Variant `numerical` marches the three `NumericalWell`s in sequence and gives
  results identical to configuring them as separate components; it is the
  shape an external subsurface simulator plugs in behind. The linked lengths
  (production length, loop depth, `layout.well_spacing`) are derived the same
  way as for the three-component AGS configs.
  Both variants take the loop's mass flow and temperature at the injection
  wellhead and its pressure at the production wellhead
  (`sim_config.target_extraction_pressure`), and solve for the injection
  pressure, the way RAFT's own template sets the well up; this keeps the
  injected mass rate under tango's control if RAFT loses fluid to storage or
  leak-off (GitHub #63). `SystemBCIteration` hands that pressure to the
  surface plant in the same pass (`SurfaceComponent.set_injection_pressure`)
  and waits for it to settle (|ΔP| < 1 kPa), so the surface
  `injection_pressure` in these templates is only the first timestep's
  starting guess. The `numerical` variant finds the injection pressure by
  shooting and reproduces a separate-well run's injection pressure and cell
  profiles to within 7e-11 over 25 years (GitHub #130). A topology diagram,
  `docs/diagrams/AGS_ORC_electric_raft_topology.svg`, marks where tango and
  RAFT exchange these boundary conditions and how each timestep's passes
  converge.
- **Optional `raft` dependency group** for the RAFT wellbore/rock simulator
  (`just setup-raft`, or `uv sync --group raft`), pinned to release tag `v0.2.1`. Plain
  `uv sync` never fetches it; see the install guide (`docs/guides/install.md`) for access to the private repo.
  RAFT runs from a source checkout only: the PyPI package has no `raft`
  extra and leaves out the RAFT example (`templates/AGS_ORC_electric_raft.yml`,
  `templates/raft/`) until RAFT's own PyPI name is settled.
  With direnv, a git-ignored `.envrc.local` can set `TANGO_UV_SYNC_ARGS` so
  the automatic sync keeps optional groups installed.
- **`grouped_subsurface` variant `raft`**: RAFT simulates the loop's wells and
  the surrounding rock (`templates/AGS_ORC_electric_raft.yml`, same
  site and plant as the numerical example). `tango_core.external.raft_wrapper.RaftWrapper`
  (the config's `raft:` block) drives RAFT one trial per injection-enthalpy
  iteration and accepts the last one per timestep, converting between
  tango's enthalpy and RAFT's temperature. RAFT's config template and mesh
  (`templates/raft/`, made by hand; the example's mesh is committed
  to git) are checked against the tango config rather than
  overridden. Its `state`/`history` record, per timestep, RAFT's inlet
  and outlet values, the solves and wall time the timestep took, RAFT's
  step statistics for the accepted trial (internal steps, attempts, cuts,
  and the size of every internal step), and RAFT's profile along the well
  (pressure, temperature, and enthalpy at each node; mass flow, Reynolds
  number, and heat transfer coefficient for each element). The step sizes
  and profiles are lists per timestep, so they are in `.results.yml`, not
  the CSV. `raft.verbosity` (`quiet`, `lite`, `full`) sets RAFT's own console
  output, separately from tango's `--log-level`. With `tango_core run
  --save-dir`, RAFT keeps its own output (matrix and well VTKs at the
  template's `output_vtk`, its flow log) in `<stem>.raft/`; without it, RAFT
  writes no VTKs and keeps nothing.
  The RAFT template sets `NR_tol` to 1e-8 instead of RAFT's 1e-7: RAFT
  divides its residual by the mesh's 12,054 nodes, so at 1e-7 the
  production flow could be off by ~1.2e-3 of the injected rate, above
  tango's 1e-3 check.
- **RAFT failures that used to pass silently now raise:** a step RAFT
  accepted at `timestep_min` with an extrapolation error above `rel_error_T`
  (`ConvergenceError`). tango checks only what crosses the coupling: the
  production flow against the injected rate (1e-3, `ConfigError`) and a
  liquid outlet (`SaturationError`); RAFT's profile along the well is
  recorded but not checked, since it's RAFT's interior.
- **The RAFT template's well boundary conditions are checked, not switched.**
  `RaftWrapper.prepare` requires the template's well inlet group to take a
  flux and a temperature and its outlet group a pressure (all
  `function: external`, as in RAFT's own example template) and raises
  `ConfigError` naming any mismatch; it used to overwrite them silently.
- **Grouped subsurface docs page** (`docs/components/grouped-subsurface.md`),
  with `grouped_subsurface`'s config keys, its segment and `raft:` blocks,
  and its outputs generated by `tools/gen_reference.py`, which now documents
  nested config blocks.
- **CI runs one simulated year on the real RAFT** (job "tests with RAFT",
  needs the `RAFT_DEPLOY_KEY` secret), so a change in RAFT's coupling API
  fails CI.
- `FluidState.with_PQ()`/`update_PQ()`: saturation states.
- `Component.accept_timestep()`: called once per timestep after the final
  solve, before `record()`; a no-op unless a component keeps state outside
  tango (e.g. in an external simulator).
- **Docs site** — `mkdocs.yml` (read by Zensical), a `docs` dependency
  group, `just docs` / `just docs-build`, and `.github/workflows/docs.yml`,
  which builds on every PR and deploys to GitHub Pages once the site is
  confirmed org-private (`PAGES_PRIVATE`).
- **Architecture and runtime pages** — layer graph, config-to-objects,
  component circuit, nested loops, BC iteration and one-run diagrams under
  `docs/architecture/` and `docs/runtime/`; a `README.md` in each
  `src/tango_core/` subpackage; API reference from the docstrings.
- **README banner and diagrams** — a wordmark banner in the cold-to-hot
  gradient (`tools/readme_assets.py`), a hero and three editable
  `.drawio.svg` diagrams built around one system pictogram: what TANGO
  models, how you use it, and how the code is organized. All are generated by
  `just diagrams` from `tools/diagrams/`.
- **Component pages** (wells, reservoir, surface plant, economics), an
  **optimization guide**, and a **config reference** and **outputs
  reference** whose tables are generated from the code by
  `tools/gen_reference.py` (`just docs-gen`; checked in CI). 155 field
  docstrings were drafted for them and are marked
  `TODO(docs): drafted, review.` until reviewed.
- **Glossary** (`docs/guides/glossary.md`) and an **internal docs preview**
  (`mkdocs.internal.yml`, `just docs-internal`) that adds the task log,
  roadmap, and archive; until the public release, the org-private Pages
  site deploys this build.
- **`AGENTS.md`** at the root, in `docs/` and in `src/tango_core/components/`;
  `CLAUDE.md` and `GEMINI.md` point to it.
- **Project files** — `SECURITY.md` (private vulnerability reporting on
  GitHub), `CITATION.cff`, `.editorconfig`, and GitHub templates for pull
  requests, bugs, features and tasks.
- **GitHub Actions CI** (`.github/workflows/tests.yml`) — format check, lint,
  mypy strict, the generated-docs check, and the pre-push test selection
  (`-m "not slow and not perf"`) on macOS, Linux and Windows, on every pull request and push to `main` and `develop`;
  `license-check.yml` gates releases; `.github/workflows/docs.yml` builds the docs
  site on every pull request.
- **Coverage matrix complete**: `AGS_ORC_electric.yml`,
  `hydro_direct_heat.yml`, `CPG_direct_heat.yml`, `CO2_EGS_direct_heat.yml`,
  `CO2_AGS_direct_heat.yml`, and the CO2 power cells, including direct-CO2
  plants `CO2_EGS_electric.yml` and `CO2_AGS_electric.yml` (the CO2 itself
  drives the turbine; LCOE 0.40 and 2.89 vs 1.55 and 10.9 for the binary
  versions). Matrix and per-config review checklist: GitLab #67.
- **Interactive P-h phase diagrams** (GitLab #56): `tango_core run
  --save-dir` writes one Plotly `<config>.phase_<fluid>.html` per working
  fluid, with a year slider, configurable isotherms/isentropes/isochores/
  quality lines (`--phase-diagram-config`), a shaded two-phase region, a
  phase-color legend, and wells drawn along their computed profiles
  (including the downhole pump step). `just phase-diagrams` writes every
  config's into gitignored `scratch_output/<config>/`.
- **Run-time guards** in `GraphSurface`, as typed errors that optimizers
  treat as infeasible designs:
  - `PassivePressureRiseError`: a heat exchanger, valve, separator, mixer
    or cycle closer whose outlet pressure is above its inlet (TESPy solves
    a fixed absolute `p_out` above the real inlet as free compression).
  - `NegativeNetPowerError`: a turbine plant that consumes more power than
    it makes. Checked once per timestep, on the converged state.
  - `ValveCannotRaisePressureError`: a `PumpOrValve` on its Valve leg whose
    pressure would rise. The only power-state error that retries the node
    as a pump; any other is reported as itself.
  - `NegativeNetThermalError`: a heat plant whose produced fluid has cooled
    so far (e.g. a depleted reservoir) that its `net_thermal` exchangers
    would heat it. Checked once per timestep, on the converged state.
  - `TESPyConvergenceError`: an unconverged TESPy solve, except TESPy's
    measured ~1 J/kg stall on a pump drawing exactly saturated liquid,
    which is used with a warning naming the pump.
- **`subcooling_K`** surface-node key (TESPy `Td_bp`, `td_bubble` since
  TESPy 0.11): an outlet that many
  kelvin below saturation at its actual pressure.
- **Third-party license tooling**: `tools/check_licenses.py` records the
  dependency graph (direct/indirect, depth, scope), evaluates license
  expressions, supports reviewed approvals, and draws a draw.io dependency
  tree; a `license_check` CI job runs on MRs into `main` and on release
  tags.
- **`docs/SOURCES.md`**, a verified bibliography that code and configs cite
  by key; `docs/` is now user-facing (shipped in the wheel), with developer
  docs in `dev_docs/`. `dev_docs/tespy_limitations.md` lists what TESPy
  solves without complaint and TANGO's guards.

### Changed

- **Breaking: `tango_core run` needs `--save-dir DIR` or `--no-save`.** Running
  without either (or with both) now stops with an argparse error, so results
  are never lost by forgetting `--save-dir`; `--no-save` writes nothing, for
  tests and quick checks (GitHub #125).
- **One name: `tango_core`.** The import package is `tango_core`
  (`import tango_core`, `src/tango_core/`), matching the distribution
  `tango-core`, and the command is `tango_core` (`tango_core run`,
  `tango_core validate`, `tango_core init`, `tango_core --version`).
  `import tango` and `tango_cli` are gone, with no alias; update imports
  and scripts. The CLI module is `tango_core.cli`, and the source hash DVC
  tracks is `src/tango_core.hash`.
- **Python 3.12 and 3.13** are supported as well as 3.11
  (`requires-python = ">=3.11,<3.14"`); a CI job installs the package as
  a PyPI user would and runs the tests on both. numpy is capped below 2.5,
  which removed `numpy.row_stack` that pymoo 0.6.1.3 still calls.
- **Fewer runtime dependencies.** Installing `tango-core` no longer pulls
  in packages its code doesn't use (`pip`, `pexpect`, `python-arango`,
  `tqdm`, `msgpack`, `oyaml`, `termcolor`, `tabulate`, `openpyxl`,
  `seaborn`, `polars`, `jinja2`, `networkx`, `fluprodia`), type stubs, or
  DVC plugins; the pinned `pip<24` no longer downgrades pip. The `dev`
  extra is gone: development tools are an unpublished dependency group that
  `uv sync` installs.
- **Smaller source archive (sdist).** It now holds the package source,
  tests, templates, applications, and the release files (license, README,
  changelog, citation) instead of every file in the repository, and leaves
  out what the wheel leaves out: the on-hold app and the DVC locks; the
  wheel is unchanged.
- **SPDX license headers.** Every Python file starts with
  `SPDX-FileCopyrightText` and `SPDX-License-Identifier` lines, and
  `REUSE.toml` covers the other files, so the repository complies with the
  REUSE specification. A `reuse lint` prek hook keeps it that way.
- **License: Apache-2.0.** TANGO is open source under the Apache License,
  Version 2.0 (`LICENSE.txt`), copyright 2025 ETH Zurich. The proprietary
  license and the internal distribution notice (`NOTICE`) are gone. The
  package metadata declares the SPDX expression `Apache-2.0`, and
  `tango_core --version` prints the copyright and license line.
- **`example_configs/` is now `templates/`.** `tango_core init` copies it to
  `DEST/templates/`, and the wheel ships it as `tango_core/templates/`.
- **Forge** — GitHub (`GEG-ETHZ/TANGO-core`) replaces gitlab.ethz.ch for
  code, issues, pull requests, CI and releases. Install and clone commands,
  contributor workflow and release steps point to GitHub;
  `.gitlab-ci.yml` and `.gitlab/` are removed.
- **README** — rewritten as a landing page: overview, diagrams,
  requirements, installation, quickstart, documentation map, help, citation
  and license. Detailed install, run and Euler steps moved to
  `docs/guides/`.
- **CONTRIBUTING, directory READMEs, deep dives** — restructured with
  consistent titles and verified commands. `tests/README.md`
  now states correctly that the pre-push hook skips `slow` and `perf`
  tests.
- **Historical docs** — progress summaries, refactor notes and the phase
  0/1 diagrams moved to `docs/archive/`, off the site.
- **Developer docs are back in `docs/`.** The task log, roadmap, design
  notes and archive sit next to the site pages; the public build excludes
  them and the internal preview includes them. `dev_docs/` is gone. The
  wheel still ships only `docs/SOURCES.md` from `docs/`.
- **`tango_core run --save-dir`** writes the full results as
  `<name>.results.yml` (was `<name>.yml`, the same name as the input file).
- **CSV headers carry units**: every `.smry.csv`/`.econ.csv` column ends in
  its unit, e.g. `production_well_T_outlet [K]`, `LCOE [USD/kWh]`.
- **Phase diagrams** number every state point in flow order, with a
  "State points" key under the plot, and open on the final year instead of
  animating through every year on load.
- **TESPy 0.7.1 → 0.11.2** (GitLab #75). LCOE results for every example
  config are unchanged to 1e-6. ORC designs that used to fail to converge at
  random now solve every time. The `subcooling_K` surface-node key now maps
  to TESPy's `td_bubble`.
- **Linked config values have one source.** A quantity that several
  components need is written once and the rest derived
  (`tango_core.workflows.linked_quantities`); a config that gives a copy which
  disagrees raises `ConfigError` instead of running with it. Doublet:
  `reservoir.reservoir_depth` and the pump depth
  (`production_well_upper.well_length`) set the injection well's length, the
  lower production segment, `well_eff_diameter` and `hydro_static_pressure`
  (= brine density x g x depth; 2% lower than the old hand-entered 50 MPa in
  the hydro configs, 24.5 vs 25 MPa in CPG). AGS: the injection well's length
  sets the production well and the loop's depth, and the loop length sets
  `layout.well_spacing`. Every example config drops its redundant copies.
- **Numerical wells:** `num_cells` and `cell_length` are linked to
  `well_length` (give either, both if they agree, or neither for the
  default). Derived values (`T_r`, cross-section, ...) are no longer written
  by `to_dict()`, and a config that supplies one that disagrees raises
  instead of being silently overwritten; `LumpedReservoir`'s derived values
  work the same way. `set_well_length()` changes a length with an explicit
  choice of what follows it.
- **Surface-node keys are checked:** an unknown key (a typo, a renamed key)
  raises `ConfigError` instead of being ignored. The TESPy starting-pressure
  guess is now `p0_megapascals_out{N}`, in MPa like `p_out_megapascals`; the
  old `p0_out{N}` was passed to TESPy unconverted in bar, so the ORC
  configs' and opt apps' MPa values were 10x too low.
- **Realistic component efficiencies** in every example config, each with
  a citation: turbines 0.85 and surface pumps 0.75 (DiPippo 2016),
  downhole pumps 0.55 overall ESP string (van 't Spijker & Ungemach 2016).
  Three marginal examples were adjusted to stay net-positive
  (`EGS_electric.yml` deepened to a hypothetical 5000 m; `CPG_electric.yml`
  at 125 kg/s; `CO2_AGS_ORC_electric.yml` at 20 years).
- **Descriptive surface node names** in the example configs (e.g.
  `evaporator`, `preheater`, `flash_valve`, `separator`, `brine_pump`,
  `condensate_pump`, `district_heating_hx`; every `PumpOrValve` is
  `circulation_control`). Application parameter paths that address these
  nodes changed accordingly.
- **Binary (ORC) plant configs carry `ORC` in their file names.**
- **Condensers subcool by 1 K** (`subcooling_K: 1.0`) instead of ending at
  exactly saturated liquid, except four ORC condensers and
  `CPG_electric.yml`'s, which already sit at or below their cooling limit.
- `tango_core init` copies every application by default (`--app` narrows,
  `--no-apps` skips).
- The pre-push remote-freshness hook passes when you have rewritten your
  own pushed commits (amend/rebase), and still blocks when someone else
  pushed.

### Removed

- **The sweep apps** (`run_AGS_direct_heat_sweep`, `run_EGS_direct_heat_sweep`,
  `run_hydro_df_electric_sweep`, `sweep_demo_AGS_direct_heat`). The `opt_*`
  apps cover their configs; `Workflow`'s docstring shows the sweep pattern.
  `just apps` drops its `--slow` flag, which only ran their full grids.
- **`auto-pressure`, `auto-flow` and `auto-both` injection modes**, with
  `sim_config.max_mass_rate` and the `hydro_sf_electric_autopressure.yml`
  and `hydro_sf_electric_autoflow.yml` examples. They iterated pressure or
  flow toward a fracking threshold within each timestep; `auto-pressure`
  could cycle without converging, and `auto-both` was never implemented.
  Find operating points with the `applications/opt_*/` searches instead,
  which treat fracking as a constraint under `manual-fracking-check`.

### Fixed

- **Phase diagrams color each stretch of a well by its own phase.** A well's
  profile was drawn in one color, taken from its middle node, so an 8 km AGS
  well was colored "supercritical" along its whole length, including the top
  ~2.3 km below the critical pressure. The line now changes color where it
  crosses the critical pressure or the saturation curve. A `grouped_subsurface`
  is drawn as its three legs, labeled `injection_well`, `horizontal_well`, and
  `production_well`, and the `raft` variant's legs follow RAFT's recorded
  profile instead of one straight line.
- **Mass rate around a closed circuit is checked.** The BC iteration fed the
  surface outlet's mass rate back as the next pass's injected rate; a
  component that lost mass would have lowered the injected rate on every
  pass without an error. It now raises `ConfigError` (GitHub #63). No example
  config is affected: every component conserves mass.
- **Optimizations used the base design's well resolution.** `Minimization`
  built its template with `Workflow.to_dict()`, which pinned each numerical
  well's cell count, so AGS designs with longer wells were simulated with
  far coarser cells (an 8000 m loop in 10 cells of 800 m instead of 40 of
  200 m; up to 1.3% in LCOE). The template is now the config as written.
- **Sweeps:** the EGS direct-heat sweep never moved the lower production
  segment's starting depth with the reservoir depth, so its rock
  temperatures stayed at the base design's; the hydro_df sweep varied the
  reservoir depth and the well lengths independently; all three sweeps
  inherited the pinned cell counts above. They now build from the YAML and
  set only source values; the hydro_df one-at-a-time design drops from 59
  to 55 rows.
- **Parallel optimizations on TESPy 0.11:** `Minimization` and the surrogate
  sweep take a config dict (`base_cfg`), not a `Workflow`, so nothing
  unpicklable is sent to worker processes.
- **hydro_df's two flash-pressure parameters** give the same design in
  either application order.
- **Energy was lost at every component boundary for CO2**: components
  passed temperature and each rebuilt enthalpy from (T, P), and near CO2's
  critical point the tabular property backend lost up to ~42 kJ/kg per
  hand-off (~1.1 MW in `CO2_EGS_direct_heat.yml`). `Stream` now carries
  specific enthalpy. The wellhead-to-plant pipe now drops pressure at
  constant enthalpy (it was isothermal).
- **Production wells had their rock temperatures upside down**: the
  rock-temperature profile increased in depth along the flow, which is
  reversed for upward flow. Small effect for hydrothermal/EGS/CPG (within
  ~1%), large for closed AGS loops (`CO2_AGS_ORC_electric` LCOE 55.1 ->
  10.9).
- **The injection-enthalpy loop could accept an open loop**: its relaxed
  guess never reached the injection well, and convergence was checked
  against that unused guess (loop open by up to ~3.6 kJ/kg). Every config
  now closes within 1 kJ/kg every year.
- **`AUTO_PRESSURE`/`AUTO_BOTH` depleted the reservoir once per outer
  iteration** instead of once per timestep.
- **Free compression in two heat configs**: `CPG_direct_heat.yml` and
  `CO2_EGS_direct_heat.yml` had heat exchangers raising pressure for free,
  which had been letting them reinject dense CO2. Both now use a pressure
  ratio and an injection cooler; `CPG_direct_heat.yml` runs at 75 kg/s and
  its reservoir now supplies the heat (its CO2 had been reinjected hotter
  than the reservoir, so all delivered heat was pump work).
- **The `PumpOrValve` fallback reported the wrong error**: a negative-net-
  power or free-compression failure was retried as a pump and surfaced as
  "negative pump power".
- **A CO2 EGS power example ran away**: reinjected CO2 sat on its
  pseudo-critical density drop; `CO2_EGS_ORC_electric.yml` now cools it
  before reinjection.

---

## [1.0.1] — 2026-09-24

Patch release: completes two more cells of the example coverage matrix,
fixes two real bugs found while doing so, adds full regression coverage
for every `example_configs/` YAML plus a release-tag test gate, and adds
`tango_cli run --save-dir` (previously, running a config via `tango_cli`
directly produced no output at all — only `applications/` scripts could
save anything).

### Added

- **`EGS_electric.yml`** — completes the EGS coverage-matrix row (heat +
  power).
- **`CPG_electric.yml`** — new CPG power coverage-matrix cell, ported from
  old tango's `examples/CPG_num_pp.yml` (preserved at git tag
  `pre-tango-core-rename-2026-09-18`).
- **`tests/regtest/test_example_configs.py`** — full-length (real
  `sim_config.num_tsteps`, never a reduced smoke count) regression
  coverage for every `example_configs/*.yml`: injection-well physics
  invariants, surface net-power/thermal sanity, and a golden LCOE value
  per config. Includes a guard test that fails if a new
  `example_configs/` file ever ships without coverage. `just test
  --example-configs` runs this plus `hydro_sf_electric.yml`'s own
  dedicated, more detailed coverage in one command.
- **Release-tag test gate** (`tools/check_full_tests_before_tag_push.py`)
  — a pre-push hook that runs `just test --all` and blocks the push if a
  `vX.Y.Z` release tag is being pushed and the suite fails. Local, not
  GitLab CI, since this repo's runner is too slow for `tests/regtest/`
  (already excluded from CI for that reason).
- **`tango_cli run --save-dir DIR`** — writes `<name>.yml` (full results,
  reloadable with `Workflow.from_file()`), `<name>.smry.csv` (one row per
  timestep, one column per component's own scalar history field), and
  `<name>.econ.csv` (one row, the economic component's final state).
  Saving is opt-in; nothing is written without this flag.
- **Per-config CoolProp backend selection** (`common.coolprop_backend`) —
  BICUBIC's tabulated backend has coarse resolution right at a fluid's
  critical point; a config can now opt into the exact (slower) HEOS
  backend near one instead.
- New TANGO Commandment: every `example_configs/` YAML must be
  regression-tested (see `CONTRIBUTING.md`).

### Fixed

- **`CPG_electric.yml`'s surface plant physics**: held CO2 supercritical
  through the whole cycle, including the turbine/condenser outlet
  pressures — but an absolute pressure only has real physical meaning
  where temperature and pressure are locked together by a fluid's
  saturation curve, which doesn't exist above the critical point. Fixed
  by condensing CO2 after the turbine instead, the same mechanism
  `hydro_sf_electric.yml`'s water cycle and old tango's own CPG model
  both use.
- **`CPG_electric.yml`'s `LCOE` was `NaN`**: its condenser's
  `cooling_tower_mode: DRY` gave a parasitic cooling-tower power draw
  that exceeded its own net turbine output (CPG condenses its entire
  flow, unlike `hydro_sf_electric.yml`'s small flash-split fraction, so
  this term matters far more here) — and `DRY` was never grounded in
  what old tango's own config actually used (`WET`, its unoverridden
  default). Fixed by switching to `WET`.
- Two mis-attributed physics citations: Adams → Zhang for the well
  heat-loss model, Adams → Birdsell for the well-pattern impedance
  formula (both verified against Crossref/DataCite).
- `--p`/similar ambiguous CLI abbreviations across `applications/`
  scripts used to fail with a confusing "ambiguous option" error instead
  of a clear one (`allow_abbrev=False` added everywhere); a script whose
  `--help` silently ran its sweep instead of showing help;
  `run_hydro_df_electric_sweep.py`'s docstring/`--help` now states its
  design-matrix size and that it's fixed, not tunable at runtime.
- An orphaned old-tango-vs-new-tango parity test (`test_lcoe_parity`)
  survived — with its original, much-looser tolerance — long after the
  actual comparison it once ran against was deleted. Replaced with a
  tight self-consistency golden-value check, consolidated into
  `test_example_configs.py` alongside every other config's.

### Changed

- **`just demos` renamed to `just apps`** — its job is smoke-testing
  `applications/` scripts; `example_configs/` regression coverage moved
  to `just test --example-configs`/`--all` instead of living in this
  recipe.

---

## [1.0.0]

The first public release. This entry covers everything between `old-tango-main-2026-06-08`
(the last commit before the multi-month `tango_next` rewrite landed on `main`) and this tag —
a full rewrite of TANGO's core, squashed into a single commit
(`c5a9d8c`, "refactor to make tango robust"). Old TANGO's `src/tango/` package still exists,
preserved at git tag `pre-tango-core-rename-2026-09-18`, but is no longer part of the working
tree; everything below refers to the new implementation unless noted otherwise.

### Added

- **`GraphSurface`**: replaces bespoke per-layout Python surface-plant code with a YAML
  `nodes`/`edges` graph. New surface configurations are authored as data, not new component
  classes.
- **`LockedState`**: enforces that every value meant to be recomputed each simulated year
  actually is — raises immediately instead of silently reusing a stale number from the
  previous timestep.
- **`InjectionPolicy`**: replaces three separate, ambiguous fracking-safety settings from old
  TANGO with a single explicit setting (5 modes: manual, manual+check, auto-pressure,
  auto-flow, auto-both).
- **Real economic model and multi-objective optimizer (`pymoo_api`)**: replaces a placeholder
  economic model. Supports HPC/Euler-parallelized sweeps with automatic worker sizing, mid-run
  checkpointing, and warm-starting, and saves every evaluated design as a ready-to-run file
  (rather than only a single "recommended" design as before). Wires parameters and objectives
  through a small set of composable functions instead of old TANGO's `eval`-based
  configuration.
- **Pydantic-based config validation** (`src/tango/core/specs.py`): raises typed
  `ConfigError`s and warnings for out-of-range, missing, or contradictory configuration
  values, replacing untyped dict-based config handling.
- **AGS (closed-loop) direct-heat system**: implemented end to end, including a
  parameter-sweep example — the first fully modern closed-loop system type in TANGO.
- **New example ports**: added a supercritical-CO2 power-generation topology
  (`CPG_electric.yml`) and the ORC power cycle (ported onto `GraphSurface`).
- **Adaptive well discretization**: scales segment count automatically with well length
  (manual override still available).
- **CI-enforced regression tests**: compare new-TANGO output against golden snapshots and
  against old TANGO's own results.
- **"TANGO Commandments"**: added a short list of hard design rules to `CONTRIBUTING.md`
  (e.g. every closed fluid loop must contain a pump/compressor), each tied to the real bug
  that motivated it.

### Changed

- **Downhole production-well pump model**: replaced constant-temperature (isothermal) pump
  with an entropy-conserving (isentropic) model including an efficiency penalty — a more
  accurate ~53% pump-power increase for one benchmark design.
- **Production-well pump pressure targeting**: replaces a one-shot correction with a real
  iterative (secant-method) solve that accounts for density feedback on friction loss.
- **Fluid-property evaluation**: switches the hot path to a pre-tabulated/interpolation mode
  of the same underlying property library — roughly halves that hotspot's cost, for up to an
  18% total runtime improvement (about 2x on surface-solver-heavy runs).
- **AGS closed loop**: adds a real circulation pump (previously thermosiphon-only); requires
  every closed fluid loop to contain a pump or compressor, enforced at construction time.
- Labels optimizer output columns explicitly as decision-variable, objective, or
  reported-only, and shows real units on plot axes.
- Catches CoolProp failures inside the surface-plant solver as a single failed design,
  instead of crashing an entire optimization run.

### Fixed

Real physics/correctness bugs found while porting old TANGO's behavior to the new
implementation (see `docs/bugs-fixed-in-tango.md` for full detail on each):

- Fixed AGS never advancing simulated time past year one in old TANGO (a fake-convergence
  bug) — every downstream multi-year AGS number from the old system was invalid. The new
  implementation's `LockedState` guardrail structurally cannot have this bug.
- Fixed the new implementation's own reservoir initial-pressure formula, which borrowed a
  safety-ceiling formula instead of the true initial condition (~12% error); now agrees with
  old TANGO to sub-microkelvin precision.
- Fixed an AGS well-depth bug: a well starting partway down another well segment had its
  surrounding rock temperature computed as if it started at the surface, modeling a heat
  *sink* as a heat *source*. Corrected the best-case AGS design temperature from 92.7°C to
  136.6°C.
- Fixed old TANGO's well-cost safety-limit formula, which used diameter where the equation
  called for radius (off by a factor of `-ln(2)`).
- Fixed old TANGO's `check_fracking`, which didn't gate what its name implied (only capped
  flow, not pressure) — superseded by the unified `InjectionPolicy`.
- Fixed old TANGO's boolean config fields, which used `== "yes"` string comparisons so `True`
  in YAML silently did nothing — the new implementation uses real booleans throughout.
- Fixed old TANGO silently swallowing solver non-convergence (warning and proceeding, or
  reusing the last unconverged guess) — the new implementation raises `ConvergenceError`.
- Fixed the economic model double-counting well mobilization cost when a well was split into
  multiple physics sub-components.
- Fixed numerically-marched wells falling about 1% short of their declared length (an
  off-by-one in the march step count).
- Fixed the optimizer scoring a crashed design better than a design that ran but failed — a
  crash now always scores strictly worse.

### Known limitations

- **MOOSE-coupled examples** (~55 configs) cannot currently be run — hardcoded to a former
  team member's machine with no remaining documentation. Not part of this release.
- **Pump electricity accounting** needs human-in-the-loop verification before net-power or
  LCOE outputs should be trusted; the current implementation is based on static code analysis
  only.
- **`GraphSurface`'s fixed outlet pressures** (flash pressure, condensing pressure) are a
  deliberate modeling choice — real plant control targets, not derived quantities — but are
  only self-consistent if calibrated to the site's assumed conditions, and nothing currently
  checks that. Old TANGO's pressure-monotonicity sanity guard has no equivalent yet. See
  `docs/TANGO_vision_and_roadmap/README.md` for the full discussion.
- **Seasonal heat-demand variation** is not modeled — direct-heat and cogeneration examples
  run at constant mass flow.
- **Combined heat-and-power (cogeneration)** has topology precedent and support in
  `GraphSurface`, but the economic side (how to compute/report a combined levelized cost)
  needs a design decision before an example is built.
- Deleted old TANGO's `examples/` directory and its example-coverage audit as part of this
  release's cleanup; preserved at git tag `pre-tango-core-rename-2026-09-18` for anyone who
  needs to consult them.

---

<!-- Version comparison links — verify and update when cutting a release -->
[In Development]: https://github.com/GEG-ETHZ/TANGO-core/compare/v1.2.0...HEAD
[1.2.0]: https://github.com/GEG-ETHZ/TANGO-core/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/GEG-ETHZ/TANGO-core/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/GEG-ETHZ/TANGO-core/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/GEG-ETHZ/TANGO-core/compare/old-tango-main-2026-06-08...v1.0.0
