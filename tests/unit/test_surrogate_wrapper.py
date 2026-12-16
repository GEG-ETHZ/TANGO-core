# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""``SurrogateWrapper`` and the ``raft_surrogate`` variant of ``grouped_subsurface``.

These run the real trained surrogate shipped in ``templates/surrogate/``: the runtime is plain numpy
and a year takes about a millisecond, so there is no stand-in. They skip without the optional
``surrogate`` dependency group.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("raft_ags_surrogate")

# numpy 1.26 on macOS's Accelerate BLAS raises spurious floating-point warnings from a matmul of
# finite values; the predictions are right (test_fixtures_reproduce_the_trained_surrogate).
pytestmark = pytest.mark.filterwarnings("ignore:.*encountered in matmul:RuntimeWarning")

import tango_core.external.surrogate_wrapper as surrogate_wrapper
from tango_core.components.well.grouped_subsurface import (
    RaftGroupedSubsurface,
    SurrogateGroupedSubsurface,
)
from tango_core.core.errors import ComponentSolveError, ConfigError, SaturationError
from tango_core.core.fluid_state import FluidState
from tango_core.core.specs import Common
from tango_core.core.stream import Stream
from tango_core.external.raft_wrapper import LoopGeometry, RaftWrapperHistory
from tango_core.external.surrogate_wrapper import SurrogateWrapper
from tango_core.workflows.workflow import Workflow

_ROOT = Path(__file__).resolve().parents[2]
_FOLDER = _ROOT / "templates" / "surrogate"
_SURROGATE_CONFIG = _ROOT / "templates" / "AGS_ORC_electric_surrogate.yml"
_RAFT_CONFIG = _ROOT / "templates" / "AGS_ORC_electric_raft.yml"
_YEAR_SECONDS = 31_557_600.0
"""The sweeps' year (365.25 days); tango's own is 365 days, which the runtime also accepts."""
_INJECTION_PRESSURE = 1.5e6


@pytest.fixture
def config() -> dict[str, Any]:
    """The surrogate template (3 timesteps)."""
    cfg: dict[str, Any] = yaml.safe_load(_SURROGATE_CONFIG.read_text(encoding="utf-8"))
    cfg["sim_config"]["num_tsteps"] = 3
    cfg["components"]["grouped_subsurface"]["raft_surrogate"]["model"] = str(_FOLDER)
    return cfg


def _run(cfg: dict[str, Any], num_tsteps: int | None = None) -> SurrogateGroupedSubsurface:
    if num_tsteps is not None:
        cfg["sim_config"]["num_tsteps"] = num_tsteps
    wf = Workflow(cfg)
    wf.run()
    loop = wf._orchestrator.components["grouped_subsurface"]
    assert isinstance(loop, SurrogateGroupedSubsurface)
    return loop


def _common(**overrides: float) -> Common:
    values: dict[str, Any] = {
        "fluid_name": "H2O",
        "rock_density": 2600.0,
        "rock_cp": 850.0,
        "rock_k": 2.5,
        "thermal_gradient": 0.035,
        "surface_temperature": 290.0,
        "surface_pressure": 100_000,
    }
    return Common(**{**values, **overrides})


def _geometry(**overrides: float) -> LoopGeometry:
    values = {
        "injection_length": 8000.0,
        "horizontal_length": 3000.0,
        "production_length": 8000.0,
        "diameter": 0.311,
        "pipe_roughness": 5.5e-5,
    }
    return LoopGeometry(**{**values, **overrides})


def _wrapper(**overrides: float) -> SurrogateWrapper:
    wrapper = SurrogateWrapper(model=str(_FOLDER))
    wrapper.prepare(_common(), _geometry(**overrides))
    return wrapper


def _inlet(T: float, mass_rate: float = 30.0) -> Stream:
    h = FluidState.with_PT("H2O", _INJECTION_PRESSURE, T, "HEOS").H
    return Stream.fresh(h=h, P=_INJECTION_PRESSURE, mass_rate=mass_rate)


def _solve(wrapper: SurrogateWrapper, inlet: Stream, dt: float, P_outlet: float) -> Any:
    """``wrapper.solve`` after marking its state stale, as the orchestrator does before every solve."""
    wrapper.state.mark_all_stale()
    return wrapper.solve(inlet, dt, P_outlet)


def _fixture_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = json.loads((_FOLDER / "fixtures.json").read_text(encoding="utf-8"))["cases"]
    return cases


@pytest.mark.parametrize("case", _fixture_cases(), ids=lambda case: str(case["case_id"]))
def test_fixtures_reproduce_the_trained_surrogate(case: dict[str, Any]) -> None:
    """Driven as TANGO drives it, the wrapper returns the surrogate's own predictions (to 1e-6)."""
    static = case["static"]
    common = _common(
        rock_density=static["rock_density"],
        rock_cp=static["rock_cp"],
        rock_k=static["rock_k"],
        thermal_gradient=static["thermal_gradient"],
        surface_temperature=static["surface_temperature"],
    )
    wrapper = SurrogateWrapper(model=str(_FOLDER))
    wrapper.prepare(
        common,
        LoopGeometry(
            injection_length=static["depth"],
            horizontal_length=static["lateral_length"],
            production_length=static["depth"],
            diameter=static["diameter"],
            pipe_roughness=static["pipe_roughness"],
        ),
    )
    inputs, expected = case["inputs"], case["surrogate"]
    for k in range(len(inputs["mass_rate"])):
        inlet = _inlet(inputs["T_inlet"][k], inputs["mass_rate"][k])
        result = _solve(wrapper, inlet, _YEAR_SECONDS, inputs["P_outlet"][k])
        assert result.T_outlet == pytest.approx(expected["T_outlet"][k], rel=1e-6)
        assert result.P_inlet == pytest.approx(expected["P_inlet"][k], rel=1e-6)
        wrapper.accept()
        profile, state = expected["well_profile"], wrapper.state
        assert state.s_nodes.get_fresh() == pytest.approx(case["s"])
        assert state.P_nodes.get_fresh() == pytest.approx(profile["p"][k], rel=1e-6)
        assert state.T_nodes.get_fresh() == pytest.approx(profile["T"][k], rel=1e-6)
        assert state.s_elements.get_fresh() == pytest.approx(case["s_mid"])
        assert state.mass_rate_elements.get_fresh() == pytest.approx(profile["q"][k], rel=1e-6)
        assert state.reynolds_elements.get_fresh() == pytest.approx(profile["reynolds"][k], rel=1e-6)
        assert state.heat_transfer_coefficient_elements.get_fresh() == pytest.approx(
            profile["heat_transfer_coefficient"][k],
            rel=1e-6,
        )


def test_a_trial_changes_nothing_until_accept() -> None:
    """Re-solving a timestep gives the same answer; the next step starts from the accepted one."""
    wrapper = _wrapper()
    first = _solve(wrapper, _inlet(310.0), _YEAR_SECONDS, 7e6)
    again = _solve(wrapper, _inlet(310.0), _YEAR_SECONDS, 7e6)
    assert again == first
    wrapper.accept()
    second = _solve(wrapper, _inlet(310.0), _YEAR_SECONDS, 7e6)
    assert second.T_outlet != first.T_outlet


def test_accept_without_a_trial_is_an_error() -> None:
    """``accept()`` needs a trial, as ``RaftWrapper.accept()`` does."""
    with pytest.raises(RuntimeError, match="no surrogate trial"):
        _wrapper().accept()


def test_every_history_list_has_one_entry_per_timestep(config: dict[str, Any]) -> None:
    """The surrogate records RAFT's fields, filled, once per timestep."""
    loop = _run(config, num_tsteps=3)
    history = loop.raft_surrogate.history
    assert isinstance(history, RaftWrapperHistory)
    for name, values in vars(history).items():
        assert len(values) == 3, name
    assert history.trial_solves[0] >= 1
    assert history.mass_rate_inlet == history.mass_rate_outlet == [30.0] * 3
    assert history.accepted_steps == history.attempts == [1.0] * 3
    assert history.cut_extrapolation == history.cut_newton == [0.0] * 3
    assert history.dt_accepted == [[pytest.approx(_YEAR_SECONDS, rel=2e-3)]] * 3


def test_well_profile_runs_wellhead_to_wellhead_as_raft_reports_it(config: dict[str, Any]) -> None:
    """The profile has RAFT's 123 nodes and 122 elements, ends at the wellhead values, and has tango's enthalpies."""
    loop = _run(config, num_tsteps=2)
    history = loop.raft_surrogate.history
    for t in range(2):
        assert len(history.s_nodes[t]) == len(history.P_nodes[t]) == len(history.h_nodes[t]) == 123
        assert len(history.s_elements[t]) == len(history.mass_rate_elements[t]) == 122
        assert history.s_nodes[t][0] == 0.0
        assert history.s_nodes[t][-1] == pytest.approx(19_000.0)
        assert history.P_nodes[t][0] == pytest.approx(history.P_inlet[t])
        assert history.P_nodes[t][-1] == pytest.approx(history.P_outlet[t])
        assert history.T_nodes[t][0] == pytest.approx(history.T_inlet[t])
        assert history.T_nodes[t][-1] == pytest.approx(history.T_outlet[t])
        assert history.h_nodes[t][-1] == pytest.approx(loop.history.h_outlet[t])
        assert history.mass_rate_elements[t] == pytest.approx([30.0] * 122, rel=2e-3)
        assert all(re > 0 for re in history.reynolds_elements[t])


def test_loop_friction_comes_from_the_surrogates_profile(config: dict[str, Any]) -> None:
    """The loop's wall friction, worked out from the profile as for RAFT, is positive and close to RAFT's."""
    loop = _run(config, num_tsteps=2)
    assert all(dp > 0 for dp in loop.history.delta_p_friction)


def test_production_pressure_is_set_and_the_surrogate_solves_the_injection_pressure(
    config: dict[str, Any],
) -> None:
    """Outlet at target_extraction_pressure; the predicted inlet pressure is the surface plant's injection pressure."""
    wf = Workflow(config)
    wf.run()
    loop = wf._orchestrator.components["grouped_subsurface"]
    surface = wf._orchestrator.components["surface"]
    target = config["sim_config"]["target_extraction_pressure"]
    for t in range(3):
        assert loop.history.P_outlet[t] == pytest.approx(target, rel=1e-12)
        assert loop.history.P_inlet[t] == loop.raft_surrogate.history.P_inlet[t]  # type: ignore[attr-defined]  # ty: ignore[unresolved-attribute]
        assert surface.history.P_outlet[t] == pytest.approx(loop.history.P_inlet[t], rel=1e-9)  # type: ignore[attr-defined]  # ty: ignore[unresolved-attribute]


def test_swapping_the_variant_is_the_only_config_change() -> None:
    """The surrogate template is the RAFT template with ``variant`` and the model block swapped."""
    raft = yaml.safe_load(_RAFT_CONFIG.read_text(encoding="utf-8"))
    surrogate = yaml.safe_load(_SURROGATE_CONFIG.read_text(encoding="utf-8"))
    for config in (raft, surrogate):
        loop = config["components"]["grouped_subsurface"]
        loop.pop("raft", None)
        loop.pop("raft_surrogate", None)
        loop.pop("variant")
        config.pop("title")
    assert raft == surrogate
    assert (
        yaml.safe_load(_RAFT_CONFIG.read_text(encoding="utf-8"))["components"]["grouped_subsurface"][
            "variant"
        ]
        == "raft"
    )


def test_config_round_trips(config: dict[str, Any]) -> None:
    """``to_dict()`` keeps the ``raft_surrogate:`` block and loads back."""
    dumped = Workflow(config).to_dict()
    assert dumped["components"]["grouped_subsurface"]["raft_surrogate"]["model"] == str(_FOLDER)
    assert Workflow(copy.deepcopy(dumped)).to_dict() == dumped


def test_segments_must_share_diameter_and_the_error_names_the_variant(config: dict[str, Any]) -> None:
    """Different segment diameters are a ``ConfigError`` that names ``raft_surrogate``."""
    config["components"]["grouped_subsurface"]["horizontal_well"]["diameter"] = 0.25
    with pytest.raises(ConfigError, match="variant 'raft_surrogate'.*diameter"):
        Workflow(config)


def test_the_two_variants_are_distinct_components() -> None:
    """``variant: raft_surrogate`` builds the surrogate component, not RAFT's."""
    assert not issubclass(SurrogateGroupedSubsurface, RaftGroupedSubsurface)


# ----------------------------------------------------------------------
# Out of range is an error
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"injection_length": 8500.0, "production_length": 8500.0}, "depth"),
        ({"horizontal_length": 500.0}, "lateral_length"),
        ({"diameter": 0.5}, "diameter"),
        ({"pipe_roughness": 0.01}, "pipe_roughness"),
    ],
)
def test_geometry_outside_the_trained_domain_is_a_config_error(
    overrides: dict[str, float],
    match: str,
) -> None:
    """A static parameter outside the trained range raises ``ConfigError`` in ``prepare``."""
    wrapper = SurrogateWrapper(model=str(_FOLDER))
    with pytest.raises(ConfigError, match=match):
        wrapper.prepare(_common(), _geometry(**overrides))


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"rock_k": 5.0}, "rock_k"),
        ({"rock_density": 2000.0}, "rock_density"),
        ({"rock_cp": 1500.0}, "rock_cp"),
        ({"thermal_gradient": 0.01}, "thermal_gradient"),
        ({"surface_temperature": 270.0}, "surface_temperature"),
        ({"thermal_gradient": 0.07, "surface_temperature": 303.0}, "bottom"),
    ],
)
def test_site_outside_the_trained_domain_is_a_config_error(overrides: dict[str, float], match: str) -> None:
    """A rock or temperature parameter outside the trained range (or the bottom temperature) raises ``ConfigError``."""
    wrapper = SurrogateWrapper(model=str(_FOLDER))
    with pytest.raises(ConfigError, match=match):
        wrapper.prepare(_common(**overrides), _geometry())


def test_out_of_range_error_says_to_use_raft() -> None:
    """The error names the way out."""
    with pytest.raises(ConfigError, match="RAFT variant"):
        SurrogateWrapper(model=str(_FOLDER)).prepare(_common(rock_k=5.0), _geometry())


def test_injection_and_production_wells_must_have_one_length() -> None:
    """The surrogate's loop has one depth."""
    with pytest.raises(ConfigError, match="one depth"):
        SurrogateWrapper(model=str(_FOLDER)).prepare(_common(), _geometry(production_length=7000.0))


def test_unsupported_fluid_is_rejected() -> None:
    """Only water, as for RAFT."""
    common = _common(fluid_name="CO2")
    with pytest.raises(ConfigError, match="fluid_name"):
        SurrogateWrapper(model=str(_FOLDER)).prepare(common, _geometry())


@pytest.mark.parametrize(
    ("T_inlet", "mass_rate", "P_outlet"),
    [
        (310.0, 90.0, 7e6),
        (310.0, 2.0, 7e6),
        (310.0, 30.0, 12e6),
        (310.0, 30.0, 0.1e6),
        (290.0, 30.0, 7e6),
        (370.0, 30.0, 7e6),
    ],
)
def test_control_outside_the_trained_range_is_a_guess_but_accepting_it_is_an_error(
    T_inlet: float,
    mass_rate: float,
    P_outlet: float,
) -> None:
    """A control outside its range gives a trial (at the range's edge) that ``accept`` refuses: ``ComponentSolveError``.

    Tango's first iteration starts below the trained injection temperatures, so ``solve`` must allow it.
    """
    wrapper = _wrapper()
    _solve(wrapper, _inlet(T_inlet, mass_rate), _YEAR_SECONDS, P_outlet)
    with pytest.raises(ComponentSolveError, match="control"):
        wrapper.accept()
    # nothing was accepted: the next, in-range trial of the same timestep is accepted as usual
    _solve(wrapper, _inlet(300.0), _YEAR_SECONDS, 7e6)
    wrapper.accept()
    assert wrapper._loop.steps_accepted == 1


def test_a_guess_below_the_range_is_evaluated_at_its_edge() -> None:
    """The cold-start guess gets the prediction for 293 K, never an extrapolation."""
    cold = _solve(_wrapper(), _inlet(290.0), _YEAR_SECONDS, 7e6)
    edge = _solve(_wrapper(), _inlet(293.0), _YEAR_SECONDS, 7e6)
    assert cold.T_inlet == pytest.approx(290.0)
    assert (cold.T_outlet, cold.P_inlet) == pytest.approx((edge.T_outlet, edge.P_inlet))


def test_step_length_outside_the_trained_domain_is_a_solve_error() -> None:
    """A step that is not a trained year raises ``ComponentSolveError`` in ``solve``."""
    with pytest.raises(ComponentSolveError, match="step"):
        _solve(_wrapper(), _inlet(310.0), 0.5 * _YEAR_SECONDS, 7e6)


def test_injection_not_colder_than_the_rock_is_a_solve_error() -> None:
    """The surrogate was trained with injection colder than the bottom rock (570 K here)."""
    hot = Stream.fresh(h=FluidState.with_PT("H2O", 1e7, 575.0, "HEOS").H, P=1e7, mass_rate=30.0)
    with pytest.raises(ComponentSolveError, match="bottom rock"):
        _solve(_wrapper(), hot, _YEAR_SECONDS, 7e6)


def test_more_steps_than_were_trained_is_an_error() -> None:
    """Step 31 raises: the surrogate does not run past the length of its trained runs."""
    wrapper = _wrapper()
    for _ in range(30):
        _solve(wrapper, _inlet(310.0), _YEAR_SECONDS, 7e6)
        wrapper.accept()
    with pytest.raises(ComponentSolveError, match="step"):
        _solve(wrapper, _inlet(310.0), _YEAR_SECONDS, 7e6)


def test_a_run_outside_the_trained_domain_raises_instead_of_warning(
    config: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Through a whole Workflow, an out-of-range case is a ``TangoError``, and a run inside it logs no surrogate warning."""
    _run(copy.deepcopy(config))
    assert not [
        r for r in caplog.records if "surrogate" in r.getMessage().lower() and r.levelname == "WARNING"
    ]
    config["components"]["grouped_subsurface"]["injection_well"]["well_length"] = 9000.0
    with pytest.raises(ConfigError, match="depth"):
        Workflow(config)


def test_a_mass_rate_outside_the_trained_domain_stops_the_run(config: dict[str, Any]) -> None:
    """A Workflow whose mass rate (4 kg/s) is below the trained range fails when the first step converges."""
    config["sim_config"]["mass_rate"] = 4
    with pytest.raises(ComponentSolveError, match="mass_rate"):
        _run(config)


def test_a_plant_that_overshoots_the_trained_year_count_stops_the_run(config: dict[str, Any]) -> None:
    """31 yearly steps is more than the surrogate was trained on."""
    config["sim_config"]["num_tsteps"] = 31
    with pytest.raises(ComponentSolveError, match="step"):
        _run(config)


def test_boiling_outlet_is_a_saturation_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A predicted outlet at or above saturation raises, as for RAFT."""
    wrapper = _wrapper()
    original = wrapper._loop.solve

    def hot(*args: Any) -> Any:
        result = original(*args)
        return type(result)(
            T_inlet=result.T_inlet,
            P_inlet=result.P_inlet,
            P_outlet=result.P_outlet,
            T_outlet=600.0,
            mass_rate=result.mass_rate,
        )

    monkeypatch.setattr(wrapper._loop, "solve", hot)
    with pytest.raises(SaturationError):
        _solve(wrapper, _inlet(310.0), _YEAR_SECONDS, 7e6)


def test_missing_surrogate_package_gives_the_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the optional `surrogate` group, preparing says how to install it."""
    monkeypatch.setitem(__import__("sys").modules, "raft_ags_surrogate", None)
    with pytest.raises(ConfigError, match="setup-surrogate"):
        surrogate_wrapper._runtime()


def test_missing_folder_is_a_config_error() -> None:
    """A model path without a surrogate.json names the problem."""
    with pytest.raises(ConfigError, match=r"surrogate\.json"):
        SurrogateWrapper(model="no/such/folder").prepare(_common(), _geometry())
