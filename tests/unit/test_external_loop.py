# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""``grouped_subsurface``'s external variant, running a loop module in TANGO's process.

The module is the profiled stand-in loop (``tests/profiled_loop.py``), which reports its well
profile and a statistic as a real loop module does, so these tests need no real model. What a
particular module does with its own config is that module's to test, in its own repository.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from external_model_examples import example_config
from profiled_loop import (
    COUNT_UNIT,
    PROFILED_LOOP_NAME,
    PROFILED_LOOP_TEMPLATE,
    TRIAL_STEPS_STATISTIC,
    ProfiledLoop,
)
from stand_in_loop import LOOP_PRESSURE_LOSS

from tango_core.components.well.grouped_subsurface import ExternalLoopSubsurface, profile_friction_loss_Pa
from tango_core.core.errors import ConfigError, ConvergenceError, SaturationError
from tango_core.workflows.workflow import Workflow

_YEAR_SECONDS = 31_536_000.0


@pytest.fixture(autouse=True)
def _use_profiled_loop(profiled_loop: type[ProfiledLoop]) -> None:
    """Every test here runs the profiled loop in TANGO's process (see tests/conftest.py)."""


@pytest.fixture
def config() -> dict[str, Any]:
    """The tests' external-loop example, 3 timesteps."""
    cfg = example_config()
    cfg["sim_config"]["num_tsteps"] = 3
    return cfg


def _run(cfg: dict[str, Any], num_tsteps: int) -> ExternalLoopSubsurface:
    cfg["sim_config"]["num_tsteps"] = num_tsteps
    wf = Workflow(cfg)
    wf.run()
    loop = wf._orchestrator.components["grouped_subsurface"]
    assert isinstance(loop, ExternalLoopSubsurface)
    return loop


def test_each_timestep_is_accepted_once_after_its_last_trial(config: dict[str, Any]) -> None:
    """Every trial starts from the accepted state; one accept per timestep; trial count recorded."""
    loop = _run(config, num_tsteps=3)
    model = ProfiledLoop.instances[0]
    assert model.committed_times == [_YEAR_SECONDS, 2 * _YEAR_SECONDS, 3 * _YEAR_SECONDS]
    trials_per_year = [sum(1 for start in model.trial_starts if start == k * _YEAR_SECONDS) for k in range(3)]
    assert loop.loop_model.history.trial_solves == [float(n) for n in trials_per_year]
    assert all(n >= 1 for n in trials_per_year)


def test_state_records_the_models_values_and_the_loop_outlet_follows_them(config: dict[str, Any]) -> None:
    """The model's wellhead values are recorded, and the loop's outlet is the model's."""
    loop = _run(config, num_tsteps=2)
    model_history = loop.loop_model.history
    assert model_history.mass_rate_inlet == [30.0, 30.0]
    assert model_history.mass_rate_outlet == [30.0, 30.0]
    for t in range(2):
        assert model_history.T_outlet[t] > model_history.T_inlet[t]
        assert model_history.P_inlet[t] == pytest.approx(model_history.P_outlet[t] + LOOP_PRESSURE_LOSS)
        assert loop.history.T_outlet[t] == model_history.T_outlet[t]
        assert loop.history.P_outlet[t] == model_history.P_outlet[t]
        assert loop.history.heat_extracted_watts[t] > 0
    assert all(seconds >= 0 for seconds in model_history.solve_seconds)


def test_production_pressure_is_set_and_the_model_solves_the_injection_pressure(
    config: dict[str, Any],
) -> None:
    """Outlet at target_extraction_pressure; the model's inlet pressure is the loop's and the surface plant's injection pressure."""
    wf = Workflow(config)
    wf.run()
    loop = wf._orchestrator.components["grouped_subsurface"]
    surface = wf._orchestrator.components["surface"]
    assert isinstance(loop, ExternalLoopSubsurface)
    target = config["sim_config"]["target_extraction_pressure"]
    # tango sends the target as the outlet's pressure condition...
    assert loop.loop_model.history.P_outlet == pytest.approx([target] * len(loop.history.P_outlet), rel=1e-12)
    for t in range(len(loop.history.P_outlet)):
        # ...the profiled loop solves the inlet pressure as the outlet's plus its fixed loss...
        P_inj = target + LOOP_PRESSURE_LOSS
        assert loop.loop_model.history.P_inlet[t] == pytest.approx(P_inj, rel=1e-12)
        assert loop.history.P_inlet[t] == loop.loop_model.history.P_inlet[t]
        assert loop.history.P_outlet[t] == pytest.approx(target, rel=1e-12)
        # ...and the surface plant delivers that injection pressure.
        assert surface.history.P_outlet[t] == pytest.approx(P_inj, rel=1e-9)
    assert ProfiledLoop.instances[0].trial_starts, "the module was never called"


def test_state_records_the_models_statistics_of_the_accepted_trial(config: dict[str, Any]) -> None:
    """The statistics the module reports for each timestep's accepted trial are recorded under its names, with its units."""
    loop = _run(config, num_tsteps=2)
    statistics = loop.loop_model.history.statistics
    assert statistics.values[TRIAL_STEPS_STATISTIC] == pytest.approx([1.0, 1.0])
    assert statistics.units[TRIAL_STEPS_STATISTIC] == COUNT_UNIT


def test_state_records_the_accepted_well_profile(config: dict[str, Any]) -> None:
    """Each timestep records the module's profile along the well, enthalpy included, from inlet to outlet."""
    loop = _run(config, num_tsteps=2)
    model_history = loop.loop_model.history
    lengths = [segment.well_length for segment in loop.segments()]
    s_corners = [0.0, lengths[0], lengths[0] + lengths[1], sum(lengths)]
    for t in range(2):
        assert model_history.s_nodes[t] == pytest.approx(s_corners)
        assert model_history.P_nodes[t][0] == model_history.P_inlet[t]
        assert model_history.P_nodes[t][-1] == model_history.P_outlet[t]
        assert model_history.T_nodes[t][0] == model_history.T_inlet[t]
        assert model_history.T_nodes[t][-1] == model_history.T_outlet[t]
        assert model_history.h_nodes[t][-1] == pytest.approx(loop.history.h_outlet[t])
        assert model_history.h_nodes[t] == sorted(model_history.h_nodes[t])


def test_config_round_trips(config: dict[str, Any]) -> None:
    """``to_dict()`` keeps the module and its template, and loads back."""
    wf = Workflow(config)
    dumped = wf.to_dict()
    assert dumped["components"]["grouped_subsurface"]["module"] == PROFILED_LOOP_NAME
    assert dumped["components"]["grouped_subsurface"]["template"] == PROFILED_LOOP_TEMPLATE
    assert Workflow(copy.deepcopy(dumped)).to_dict() == dumped


@pytest.mark.parametrize(
    ("key", "value", "match"),
    [
        ("rock_k", 2.1, "rock.thermal_conductivity"),
        ("rock_density", 2650.0, "rock.density"),
        ("surface_temperature", 284.15, "initial_temperature.surface"),
        ("thermal_gradient", 0.03, "initial_temperature.gradient"),
        ("fluid_name", "CO2", "fluid.name"),
    ],
)
def test_the_module_must_agree_with_the_site(
    config: dict[str, Any],
    key: str,
    value: float | str,
    match: str,
) -> None:
    """A tango site value that differs from the module's is a ConfigError naming the module's own key."""
    config["common"][key] = value
    with pytest.raises(ConfigError, match=match):
        Workflow(config)


def test_geometry_must_match_the_loop_the_module_is_built_for(config: dict[str, Any]) -> None:
    """Changing a well length away from the module's segment lengths is a ConfigError naming both lengths."""
    config["components"]["grouped_subsurface"]["injection_well"]["well_length"] = 5000.0
    with pytest.raises(ConfigError, match="segment lengths"):
        Workflow(config)


def test_segments_must_share_diameter(config: dict[str, Any]) -> None:
    """The loop's contract carries one well, so a segment with its own diameter is a ConfigError."""
    config["components"]["grouped_subsurface"]["horizontal_well"]["diameter"] = 0.25
    with pytest.raises(ConfigError, match="same diameter"):
        Workflow(config)


def test_flow_lost_in_the_well_is_an_error(config: dict[str, Any]) -> None:
    """A module returning a different outlet flow than the loop's mass rate is a ConfigError."""
    ProfiledLoop.flow_factor = 0.9
    with pytest.raises(ConfigError, match="constant along a sealed loop"):
        _run(config, num_tsteps=1)


def test_boiling_outlet_is_an_error(config: dict[str, Any]) -> None:
    """An outlet above saturation can't come from a module that represents liquid only."""
    ProfiledLoop.outlet_temperature_k = 700.0
    with pytest.raises(SaturationError):
        _run(config, num_tsteps=1)


def test_a_modules_convergence_failure_becomes_a_tango_convergence_error(config: dict[str, Any]) -> None:
    """The module's own convergence error surfaces as tango's ConvergenceError."""
    ProfiledLoop.failing = True
    with pytest.raises(ConvergenceError, match="did not converge"):
        _run(config, num_tsteps=1)


def test_the_output_directory_reaches_the_module_when_it_starts(
    config: dict[str, Any],
    tmp_path: Path,
) -> None:
    """set_output_dir before the run gives the module that directory, absolute; asking after it started is an error."""
    wf = Workflow(config)
    loop = wf._orchestrator.components["grouped_subsurface"]
    assert isinstance(loop, ExternalLoopSubsurface)
    target = tmp_path / f"run.{PROFILED_LOOP_NAME}"
    loop.loop_model.set_output_dir(target)
    wf.run()
    assert ProfiledLoop.instances[0].output_dir == target.resolve()
    with pytest.raises(RuntimeError, match="must be called before"):
        loop.loop_model.set_output_dir(tmp_path / "late")


def test_the_loop_works_out_its_friction_from_the_reported_well_profile(config: dict[str, Any]) -> None:
    """Each step's friction is tango's friction model along the profile the module reports, at the loop's mass rate."""
    loop = _run(config, num_tsteps=2)
    profile = loop.loop_model.history
    for step, friction in enumerate(loop.history.delta_p_friction):
        expected = profile_friction_loss_Pa(
            profile.s_nodes[step],
            profile.P_nodes[step],
            profile.h_nodes[step],
            [loop.history.mass_rate[step]] * (len(profile.s_nodes[step]) - 1),
            diameter=loop.injection_well.diameter,
            roughness=loop.injection_well.pipe_roughness,
            friction_model=loop.friction_model,
            common=loop.common,
        )
        assert friction == pytest.approx(expected)
        assert friction > 0.0
    assert loop.startup_friction_loss_Pa() == pytest.approx(loop.history.delta_p_friction[0])


def test_a_startup_pump_sized_on_a_loop_without_a_well_profile_is_a_config_error(
    config: dict[str, Any],
) -> None:
    """Without a profile the loop's friction is unknown, so sizing the startup pump on it names the way out."""
    ProfiledLoop.reports_profile = False
    with pytest.raises(ConfigError, match="no well profile.*startup_pump_sizing"):
        _run(config, num_tsteps=1)
