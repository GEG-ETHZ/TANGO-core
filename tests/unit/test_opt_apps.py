# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Smoke tests for every ``applications/opt_*`` app built on ``tango_core.pymoo_api.OptApp``.

Each app's real ``APP`` runs a full optimization with its own ``--smoke``
settings (tiny population, every decision variable narrowed to ±1% around its
value in the app's own template by ``OptApp.smoke_bounds``, any relaxed
constraints), a single process, and a fixed seed, so every evaluation
converges and the test checks the wiring (param application, objectives,
reports, CSV output, plots), not the physics. The optimization runs take
several minutes together, so they're marked slow; the bounds and round-trip
checks run by default.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd
import pytest
from pydantic import TypeAdapter

from tango_core import pymoo_api
from tango_core.core.constants import YEAR_TO_SECOND
from tango_core.core.mass_rate import MassRate, as_mass_rate
from tango_core.pymoo_api import OptApp, ParamSpec
from tango_core.workflows.workflow import Workflow

_APPLICATIONS_DIR = Path(__file__).resolve().parents[2] / "applications"
_APP_NAMES = sorted(
    p.parent.name
    for p in _APPLICATIONS_DIR.glob("opt_*/opt_*.py")
    if p.stem == p.parent.name and "APP = OptApp(" in p.read_text(encoding="utf-8")
)


def _load(name: str) -> OptApp:
    """Import ``applications/<name>/<name>.py`` as a real top-level module and return its ``APP``.

    A real import (not a file-loaded module under a synthetic name), so its
    ``ParamSpec``/``ObjectiveSpec`` callables pickle by module name.
    """
    app_dir = str(_APPLICATIONS_DIR / name)
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    module: ModuleType = importlib.import_module(name)
    app: OptApp = module.APP
    return app


@pytest.mark.parametrize("name", _APP_NAMES)
def test_default_bounds_contain_base_design(name: str) -> None:
    """Each app's template design point lies inside its production bounds."""
    app = _load(name)
    cfg = Workflow(app.base_config()).to_dict()
    for spec in app.param_specs():
        assert spec.read is not None, f"{spec.name} has no read()"
        value = spec.read(cfg)
        lo, hi = spec.bounds
        assert lo <= value <= hi, f"{name}: {spec.name}={value} outside {spec.bounds}"


@pytest.mark.parametrize("name", _APP_NAMES)
def test_param_apply_round_trips(name: str) -> None:
    """Applying a value to a config and reading it back returns the same value."""
    app = _load(name)
    cfg = app.base_config()
    for spec in app.param_specs():
        lo, hi = spec.bounds
        value = lo + 0.37 * (hi - lo)
        cfg = spec.apply(cfg, value)
        assert spec.read is not None
        assert spec.read(cfg) == pytest.approx(value), f"{name}: {spec.name}"


_POWER_OBJECTIVES = {"negative_mean_power_W": "net_power_W", "negative_mean_thermal_power_W": "net_thermal_W"}
"""Each app's mean-power objective and the economic output it must equal."""


@pytest.mark.parametrize("name", _APP_NAMES)
def test_power_objective_is_the_net_output_the_lcoe_divides_by(name: str) -> None:
    """The mean-power objective is the economics' time-weighted net output, the LCOE's denominator.

    It is averaged over the time the plant operated, so a design shut in
    early is penalized only through its LCOE. Run on an uneven grid (a
    short step, then a long one), where a plain mean of the per-step
    history would differ.
    """
    app = _load(name)
    cfg = app.base_config()
    sim_config = cfg["sim_config"]
    sim_config.pop("num_tsteps", None)
    sim_config.pop("dt_years", None)
    times = [0.25 * YEAR_TO_SECOND, 2.0 * YEAR_TO_SECOND]
    sim_config["time_stepping"] = {
        "subsystems": {
            "all": {"components": list(cfg["components"]), "grid": {"scheme": "times", "times": times}},
        },
    }
    wf = Workflow(cfg)
    wf.run()

    state = wf.to_dict()["economic"]["state"]
    objectives = [o for o in app.objective_specs if o.name in _POWER_OBJECTIVES]
    assert len(objectives) == 1, f"{name}: expected one mean-power objective"
    objective = objectives[0]
    assert objective.evaluate(wf) == pytest.approx(-state[_POWER_OBJECTIVES[objective.name]], rel=1e-12)


@pytest.mark.slow
@pytest.mark.parametrize("name", _APP_NAMES)
def test_optimization_writes_finite_pareto_csv_and_plots(name: str, tmp_path: Path) -> None:
    """A ``--smoke`` run finishes, writes finite results, and plots from them."""
    app = _load(name)
    params = app.param_specs()
    args = app.parse_args(
        ["--smoke", "--n-processes", "1", "--seed", "1", "--quiet", "--save-dir", str(tmp_path)],
    )
    _res, df, m = app.run_optimization(args)

    # The base designs are Pareto picks, and several sit right at a physical
    # edge inside the window (a fracturing threshold, the cooling or saturation
    # limit, zero net power), so some sampled designs are legitimately
    # infeasible. A run where every design fails would point at a bug instead.
    n_evaluated = args.pop_size * args.n_max_gen
    assert m.n_failures < n_evaluated, f"{name}: all {n_evaluated} evaluated designs failed"
    results = pd.read_csv(tmp_path / "pareto_results.csv")
    assert len(results) >= 1
    expected = (
        [f"par:{p.name}" for p in params]
        + [f"obj:{o.name}" for o in app.objective_specs]
        + [f"rep:{r.name}" for r in app.report_specs]
    )
    for col in expected:
        assert col in results.columns, f"{name}: missing column {col}"
    assert np.isfinite(results[expected].to_numpy(dtype=float)).all()

    app.make_plots(df, tmp_path)
    for plot in ("pareto_parallel_coordinates.png", "pareto_scatter.png", "pareto_scatter_by_param.png"):
        assert (tmp_path / plot).exists(), f"{name}: {plot} not written"


@pytest.mark.parametrize("name", _APP_NAMES)
def test_smoke_bounds_bracket_base_design(name: str) -> None:
    """``smoke_bounds`` is a window of at most ±1% around each template value, inside the production bounds."""
    app = _load(name)
    cfg = Workflow(app.base_config()).to_dict()
    smoke = app.smoke_bounds()
    for spec in app.param_specs():
        assert spec.read is not None
        value = spec.read(cfg)
        lo, hi = smoke[spec.name]
        default_lo, default_hi = spec.bounds
        assert default_lo <= lo <= value <= hi <= default_hi, f"{name}: {spec.name}"
        assert hi - lo <= 0.02 * abs(value) * (1 + 1e-12), f"{name}: {spec.name}"


class ParamsCapturedError(Exception):
    """Raised by ``capture_params`` to stop ``run_optimization`` before it simulates anything."""

    def __init__(self, params: list[ParamSpec]) -> None:
        """Keep ``params``, the decision variables ``Minimization`` was given."""
        super().__init__("captured")
        self.params = params


def capture_params(*, params: list[ParamSpec], **_unused: object) -> None:
    """Stand-in for ``Minimization``: report the params it would search."""
    raise ParamsCapturedError(params)


@pytest.mark.parametrize("smoke", [True, False])
def test_run_optimization_searches_smoke_bounds_only_with_smoke(
    smoke: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--smoke`` searches ``smoke_bounds``; a normal run searches the production bounds."""
    app = _load("opt_CPG_direct_heat")
    monkeypatch.setattr(pymoo_api, "Minimization", capture_params)
    args = app.parse_args(["--save-dir", str(tmp_path), *(["--smoke"] if smoke else [])])
    with pytest.raises(ParamsCapturedError) as caught:
        app.run_optimization(args)
    expected = app.smoke_bounds() if smoke else app.default_bounds
    assert {p.name: p.bounds for p in caught.value.params} == expected


def test_make_plots_rejects_empty_front(tmp_path: Path) -> None:
    """An empty front (no feasible design) fails with a message, not a numpy reduction error."""
    app = _load(_APP_NAMES[0])
    columns = [p.name for p in app.param_specs()] + [o.name for o in app.objective_specs]
    with pytest.raises(ValueError, match="Pareto front is empty"):
        app.make_plots(pd.DataFrame(columns=columns), tmp_path)


def test_smoke_refuses_default_outputs_dir() -> None:
    """--smoke without a throwaway --save-dir would overwrite the app's DVC-tracked outputs/."""
    app = _load(_APP_NAMES[0])
    with pytest.raises(SystemExit):
        app.parse_args(["--smoke"])


def test_hydro_df_flash_params_commute() -> None:
    """The two flash-pressure params give the same config in either application order."""
    app = _load("opt_hydro_df_electric")
    specs = {s.name: s for s in app.param_specs()}
    high, ratio = specs["high_flash_pressure_MPa"], specs["low_flash_pressure_ratio"]
    a = ratio.apply(high.apply(app.base_config(), 0.4), 0.5)
    b = high.apply(ratio.apply(app.base_config(), 0.5), 0.4)
    nodes_a = a["components"]["surface"]["power_plant"]["nodes"]
    nodes_b = b["components"]["surface"]["power_plant"]["nodes"]
    for node in ("high_pressure_flash_valve", "low_pressure_flash_valve"):
        assert nodes_a[node]["p_out_megapascals"] == pytest.approx(nodes_b[node]["p_out_megapascals"])
    assert nodes_a["low_pressure_flash_valve"]["p_out_megapascals"] == pytest.approx(0.2)


# ---------------------------------------------------------------------------
# opt_hydro_sf_electric: the mass rate's decision variables follow its template
# ---------------------------------------------------------------------------


def _flow_params(mass_rate: object) -> dict[str, ParamSpec]:
    """``opt_hydro_sf_electric._flow_params`` for a ``mass_rate`` written as in a config."""
    _load("opt_hydro_sf_electric")
    module = sys.modules["opt_hydro_sf_electric"]
    scheme = (
        as_mass_rate(mass_rate)
        if isinstance(mass_rate, float)
        else TypeAdapter(MassRate).validate_python(mass_rate)
    )
    params: dict[str, ParamSpec] = module._flow_params(scheme, (10.0, 150.0))
    return params


def test_hydro_sf_searches_the_rate_at_each_scheduled_time() -> None:
    """The template's schedule at years 0, 5, 10, 15 and 20 gives one variable per time, with the flow bounds."""
    app = _load("opt_hydro_sf_electric")
    names = [p.name for p in app.param_specs()]
    flow = [n for n in names if n.startswith("mass_rate")]
    assert flow == [f"mass_rate_{y}y_kg_per_s" for y in (0, 5, 10, 15, 20)]
    assert all(app.default_bounds[n] == (10.0, 150.0) for n in flow)


def test_changing_the_schedules_times_changes_the_variables_without_code() -> None:
    """A schedule at years 0 and 10 gives two flow variables."""
    params = _flow_params({"scheme": "schedule", "times": [0.0, 10 * 31_536_000.0], "values": [100.0, 80.0]})
    assert list(params) == ["mass_rate_0y_kg_per_s", "mass_rate_10y_kg_per_s"]


def test_a_constant_template_keeps_the_one_mass_rate_variable() -> None:
    """A number gives ``mass_rate_kg_per_s``, as before schedules."""
    params = _flow_params(149.0)
    assert list(params) == ["mass_rate_kg_per_s"]
    cfg = {"sim_config": {"mass_rate": 149.0}}
    assert params["mass_rate_kg_per_s"].apply(cfg, 80.0)["sim_config"]["mass_rate"] == 80.0


def test_a_polynomial_template_gives_one_variable_per_coefficient() -> None:
    """``c0`` takes the flow bounds, each higher coefficient plus or minus their span; apply and read round-trip."""
    params = _flow_params({"scheme": "polynomial", "coefficients": [100.0, 0.0, 0.0], "duration": 6.3e8})
    assert list(params) == ["mass_rate_c0_kg_per_s", "mass_rate_c1_kg_per_s", "mass_rate_c2_kg_per_s"]
    assert params["mass_rate_c0_kg_per_s"].bounds == (10.0, 150.0)
    assert params["mass_rate_c2_kg_per_s"].bounds == (-140.0, 140.0)
    cfg = {
        "sim_config": {
            "mass_rate": {"scheme": "polynomial", "coefficients": [100.0, 0.0, 0.0], "duration": 6.3e8},
        },
    }
    apply = params["mass_rate_c2_kg_per_s"].apply
    cfg = apply(cfg, -25.0)
    assert apply.read(cfg) == -25.0  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]
    assert cfg["sim_config"]["mass_rate"]["coefficients"] == [100.0, 0.0, -25.0]
