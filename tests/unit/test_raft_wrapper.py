# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The RAFT module as ``grouped_subsurface``'s external variant runs it, against a stand-in for RAFT.

``FakeRaftModel`` honors ``geg_raft.api.RaftModel``'s coupling contract (each
``solve`` starts from the last accepted time; ``get_fresh`` accepts the
pending trial) with a trivial physics stand-in, so these tests need neither
RAFT nor its mesh (stored with DVC), only the RAFT module (``modules/raft``),
which the dev environment installs; without it they are skipped. The real RAFT
is exercised in ``tests/regtest/test_raft_integration.py``.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any

import pytest
import yaml
from fake_raft_model import (
    FAKE_HEATING_K,
    FAKE_PRESSURE_GAIN_PA,
    RAFT_MODULE_NAME,
    RAFT_TEMPLATE,
    RAFT_TEMPLATE_NAME,
    FakeRaftModel,
)

from tango_core.components.well.grouped_subsurface import ExternalLoopSubsurface, profile_friction_loss_Pa
from tango_core.core.errors import ConfigError, ConvergenceError, SaturationError
from tango_core.external import module_log_levels
from tango_core.workflows.workflow import Workflow
from tango_module_sdk.contract.envelope import LogLevel
from tango_module_sdk.contract.subsurface_loop import LoopTrialDiagnostics

raft_backend = pytest.importorskip(
    "tango_raft_module.backend",
    reason="the RAFT module (modules/raft) is not installed",
)

_ROOT = Path(__file__).resolve().parents[2]
_RAFT_CONFIG = _ROOT / "templates" / "AGS_ORC_electric_raft.yml"
_YEAR_SECONDS = 31_536_000.0


@pytest.fixture(autouse=True)
def _use_fake_raft(fake_raft: type[FakeRaftModel], raft_in_process: None) -> None:
    """Every test here runs against ``FakeRaftModel`` in TANGO's process (see tests/conftest.py)."""


@pytest.fixture
def config(raft_template: Path) -> dict[str, Any]:
    """The RAFT example (3 timesteps); ``raft_in_process`` runs it on ``raft_template``'s folder."""
    del raft_template
    cfg: dict[str, Any] = yaml.safe_load(_RAFT_CONFIG.read_text(encoding="utf-8"))
    cfg["sim_config"]["num_tsteps"] = 3
    return cfg


def _run(cfg: dict[str, Any], num_tsteps: int) -> ExternalLoopSubsurface:
    cfg["sim_config"]["num_tsteps"] = num_tsteps
    wf = Workflow(cfg)
    wf.run()
    loop = wf._orchestrator.components["grouped_subsurface"]
    assert isinstance(loop, ExternalLoopSubsurface)
    return loop


def test_raft_config_is_the_template_plus_what_tango_owns(
    config: dict[str, Any],
    raft_template: Path,
) -> None:
    """Well size, coupling BCs and output come from tango; everything else is the template's."""
    _run(config, num_tsteps=1)
    raft_config = FakeRaftModel.instances[0].config
    template = yaml.safe_load(RAFT_TEMPLATE.read_text(encoding="utf-8"))
    assert raft_config["material"]["wells"]["diameter"] == [0.311]
    assert raft_config["material"]["wells"]["roughness"] == [5.5e-5]
    groups = {tuple(g["well"]): g for g in raft_config["boundary_conditions"] if "well" in g}
    # Mass flow and temperature in at the inlet, pressure at the outlet.
    assert groups[(0, "inlet")]["hydraulics"] == {"type": "flux", "function": "external"}
    assert groups[(0, "inlet")]["thermal"] == {"type": "temperature", "function": "external"}
    assert groups[(0, "outlet")]["hydraulics"] == {"type": "pressure", "function": "external"}
    assert "thermal" not in groups[(0, "outlet")]
    assert Path(raft_config["mesh"]["file"]) == raft_template.parent / "mesh.msh"
    assert raft_config["material"]["solid"] == template["material"]["solid"]
    assert raft_config["material"]["fluid"] == template["material"]["fluid"]
    assert raft_config["simulation"]["timestep_max"] == template["simulation"]["timestep_max"]


def test_each_timestep_is_accepted_once_after_its_last_trial(config: dict[str, Any]) -> None:
    """Every trial starts from the accepted state; one accept per timestep; trial count recorded."""
    loop = _run(config, num_tsteps=3)
    model = FakeRaftModel.instances[0]
    assert model.accepted_times == [_YEAR_SECONDS, 2 * _YEAR_SECONDS, 3 * _YEAR_SECONDS]
    trials_per_year = [sum(1 for start, _ in model.solves if start == k * _YEAR_SECONDS) for k in range(3)]
    assert loop.loop_model.history.trial_solves == [float(n) for n in trials_per_year]
    assert all(n >= 1 for n in trials_per_year)


def test_state_records_raft_values_and_loop_outlet_follows_them(config: dict[str, Any]) -> None:
    """RAFT's raw inlet/outlet values are recorded, and the loop's outlet is RAFT's."""
    loop = _run(config, num_tsteps=2)
    raft_history = loop.loop_model.history
    assert raft_history.mass_rate_inlet == [30.0, 30.0]
    assert raft_history.mass_rate_outlet == [30.0, 30.0]
    for t in range(2):
        assert raft_history.T_outlet[t] == pytest.approx(raft_history.T_inlet[t] + FAKE_HEATING_K)
        assert raft_history.P_outlet[t] == pytest.approx(raft_history.P_inlet[t] + FAKE_PRESSURE_GAIN_PA)
        assert loop.history.T_outlet[t] == raft_history.T_outlet[t]
        assert loop.history.P_outlet[t] == raft_history.P_outlet[t]
        assert loop.history.heat_extracted_watts[t] > 0
    assert all(seconds >= 0 for seconds in raft_history.solve_seconds)


def test_production_pressure_is_set_and_raft_solves_the_injection_pressure(config: dict[str, Any]) -> None:
    """Outlet at target_extraction_pressure; RAFT's inlet pressure is the loop's and the surface plant's injection pressure."""
    wf = Workflow(config)
    wf.run()
    loop = wf._orchestrator.components["grouped_subsurface"]
    surface = wf._orchestrator.components["surface"]
    assert isinstance(loop, ExternalLoopSubsurface)
    target = config["sim_config"]["target_extraction_pressure"]
    model = FakeRaftModel.instances[0]
    # tango sends the target as the outlet's pressure condition...
    assert loop.loop_model.history.P_outlet == pytest.approx([target] * len(loop.history.P_outlet), rel=1e-12)
    for t in range(len(loop.history.P_outlet)):
        # ...FakeRaftModel solves the inlet pressure as the outlet's minus its fixed gain...
        P_inj = target - FAKE_PRESSURE_GAIN_PA
        assert loop.loop_model.history.P_inlet[t] == pytest.approx(P_inj, rel=1e-12)
        assert loop.history.P_inlet[t] == loop.loop_model.history.P_inlet[t]
        assert loop.history.P_outlet[t] == pytest.approx(target, rel=1e-12)
        # ...and the surface plant delivers that injection pressure.
        assert surface.history.P_outlet[t] == pytest.approx(P_inj, rel=1e-9)
    assert model.solves, "RAFT was never called"


def test_state_records_raft_step_stats_of_the_accepted_trial(config: dict[str, Any]) -> None:
    """RAFT's ``solve_stats`` for each timestep's accepted trial are recorded under RAFT's names, as counts."""
    loop = _run(config, num_tsteps=2)
    statistics = loop.loop_model.history.statistics
    assert statistics.values["accepted_steps"] == pytest.approx([1.0, 1.0])
    assert statistics.values["attempts"] == pytest.approx([1.0, 1.0])
    assert statistics.values["dt_min_proceeds"] == pytest.approx([0.0, 0.0])
    assert statistics.units["accepted_steps"] == raft_backend.COUNT_UNIT


def test_state_records_the_accepted_well_profile(config: dict[str, Any]) -> None:
    """Each timestep records RAFT's profile along the well, enthalpy included, from inlet to outlet."""
    loop = _run(config, num_tsteps=2)
    raft_history = loop.loop_model.history
    lengths = [segment.well_length for segment in loop.segments()]
    s_corners = [0.0, lengths[0], lengths[0] + lengths[1], sum(lengths)]
    for t in range(2):
        assert raft_history.s_nodes[t] == pytest.approx(s_corners)
        assert raft_history.P_nodes[t][0] == raft_history.P_inlet[t]
        assert raft_history.P_nodes[t][-1] == raft_history.P_outlet[t]
        assert raft_history.T_nodes[t][0] == raft_history.T_inlet[t]
        assert raft_history.T_nodes[t][-1] == raft_history.T_outlet[t]
        assert raft_history.h_nodes[t][-1] == pytest.approx(loop.history.h_outlet[t])
        assert raft_history.h_nodes[t] == sorted(raft_history.h_nodes[t])


def test_step_accepted_at_timestep_min_above_tolerance_raises(config: dict[str, Any]) -> None:
    """A step RAFT accepted at ``timestep_min`` despite its error is a ConvergenceError, not a silent pass."""
    FakeRaftModel.dt_min_proceeds = 1
    with pytest.raises(ConvergenceError, match="timestep_min"):
        _run(config, num_tsteps=1)


def test_config_round_trips(config: dict[str, Any]) -> None:
    """``to_dict()`` keeps the module and its template, and loads back."""
    wf = Workflow(config)
    dumped = wf.to_dict()
    assert dumped["components"]["grouped_subsurface"]["module"] == RAFT_MODULE_NAME
    assert dumped["components"]["grouped_subsurface"]["template"] == RAFT_TEMPLATE_NAME
    assert Workflow(copy.deepcopy(dumped)).to_dict() == dumped


@pytest.mark.parametrize(
    ("key", "value", "match"),
    [
        ("rock_k", 2.1, "therm_cond"),
        ("rock_density", 2650.0, "density"),
        ("surface_temperature", 284.15, "T_ini"),
        ("thermal_gradient", 0.03, "T_grad"),
    ],
)
def test_template_must_agree_with_the_site(
    config: dict[str, Any],
    key: str,
    value: float,
    match: str,
) -> None:
    """A tango site value that differs from the template's is a ConfigError naming the template key."""
    config["common"][key] = value
    with pytest.raises(ConfigError, match=match):
        Workflow(config)


def test_geometry_must_match_the_template_alignment(config: dict[str, Any]) -> None:
    """Changing a well length away from the template's alignment is a ConfigError naming both lengths."""
    config["components"]["grouped_subsurface"]["injection_well"]["well_length"] = 5000.0
    with pytest.raises(ConfigError, match="segment lengths"):
        Workflow(config)


def test_segments_must_share_diameter(config: dict[str, Any]) -> None:
    """RAFT models one well, so a segment with its own diameter is a ConfigError."""
    config["components"]["grouped_subsurface"]["horizontal_well"]["diameter"] = 0.25
    with pytest.raises(ConfigError, match="same diameter"):
        Workflow(config)


def test_a_tango_fluid_other_than_the_templates_is_rejected(config: dict[str, Any]) -> None:
    """A tango fluid that differs from the template's is a ConfigError naming the template key."""
    config["common"]["fluid_name"] = "CO2"
    with pytest.raises(ConfigError, match="material.fluid.fluid_type"):
        Workflow(config)


def test_a_template_fluid_the_raft_module_does_not_support_is_rejected(
    config: dict[str, Any],
    raft_template: Path,
) -> None:
    """The RAFT module refuses a template fluid it has no TANGO name for, as a ConfigError in TANGO."""
    template = yaml.safe_load(raft_template.read_text(encoding="utf-8"))
    template["material"]["fluid"]["fluid_type"] = "CarbonDioxide"
    raft_template.write_text(yaml.safe_dump(template), encoding="utf-8")
    with pytest.raises(ConfigError, match="CarbonDioxide"):
        Workflow(config)


def test_flow_lost_in_the_well_is_an_error(config: dict[str, Any]) -> None:
    """RAFT reporting a different inlet flow than the loop's mass rate is a ConfigError."""
    FakeRaftModel.flow_factor = 0.9
    with pytest.raises(ConfigError, match="constant along a sealed loop"):
        _run(config, num_tsteps=1)


def test_boiling_outlet_is_an_error(config: dict[str, Any]) -> None:
    """An outlet above saturation can't come from RAFT's single-phase model."""
    FakeRaftModel.outlet_temperature_k = 700.0
    with pytest.raises(SaturationError):
        _run(config, num_tsteps=1)


def test_raft_convergence_failure_becomes_a_tango_convergence_error(config: dict[str, Any]) -> None:
    """RAFT's TimestepError surfaces as tango's ConvergenceError."""
    FakeRaftModel.fail = True
    with pytest.raises(ConvergenceError, match="RAFT failed to converge"):
        _run(config, num_tsteps=1)


def test_missing_mesh_points_at_dvc(config: dict[str, Any], raft_template: Path) -> None:
    """The mesh is only needed once RAFT starts; if it's absent, the error says to `dvc pull`."""
    (raft_template.parent / "mesh.msh").unlink()
    wf = Workflow(config)
    with pytest.raises(ConfigError, match="dvc pull"):
        wf.run()


def test_raft_is_quiet_by_default_whatever_tangos_log_level(
    config: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """With TANGO logging at DEBUG and no level asked for RAFT, RAFT is built quiet."""
    caplog.set_level(logging.DEBUG)
    _run(config, num_tsteps=1)
    assert FakeRaftModel.instances[0].verbosity == "quiet"


def test_raft_logs_in_full_at_the_level_asked_for_it(
    config: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--module-log-level raft=DEBUG`` builds RAFT at its full verbosity."""
    monkeypatch.setattr(
        module_log_levels,
        "requested_levels",
        {RAFT_MODULE_NAME: LogLevel.DEBUG},
    )
    _run(config, num_tsteps=1)
    assert FakeRaftModel.instances[0].verbosity == "full"


def test_raft_writes_no_vtks_and_keeps_nothing_by_default(config: dict[str, Any]) -> None:
    """Without set_output_dir, RAFT's VTKs are off and its output directory is temporary."""
    _run(config, num_tsteps=1)
    raft_config = FakeRaftModel.instances[0].config
    assert raft_config["simulation"]["output_vtk"] == 0
    assert Path(raft_config["simulation"]["output_directory"]).name == "output"


def test_output_dir_keeps_raft_output_at_the_template_settings(
    config: dict[str, Any],
    tmp_path: Path,
) -> None:
    """set_output_dir points RAFT's output at that directory and keeps the template's output_vtk."""
    wf = Workflow(config)
    loop = wf._orchestrator.components["grouped_subsurface"]
    assert isinstance(loop, ExternalLoopSubsurface)
    target = tmp_path / "run.raft"
    loop.loop_model.set_output_dir(target)
    wf.run()
    model = FakeRaftModel.instances[0]
    raft_config = model.config
    template = yaml.safe_load(RAFT_TEMPLATE.read_text(encoding="utf-8"))
    # RAFT writes into <output_directory>/<config file stem>/, i.e. target.
    assert Path(raft_config["simulation"]["output_directory"]) == target.parent.resolve()
    assert model.config_name == "run.raft.yaml"
    assert raft_config["simulation"]["output_vtk"] == template["simulation"]["output_vtk"]
    with pytest.raises(RuntimeError, match="before raft starts"):
        loop.loop_model.set_output_dir(tmp_path / "late.raft")


@pytest.mark.parametrize(
    ("end", "change", "match"),
    [
        ("inlet", {"hydraulics": {"type": "pressure", "function": "external"}}, "inlet group's hydraulics"),
        ("inlet", {"thermal": None}, "inlet group's thermal"),
        ("outlet", {"hydraulics": {"type": "flux", "function": "external"}}, "outlet group's hydraulics"),
        ("outlet", {"thermal": {"type": "temperature", "function": "external"}}, "outlet group sets thermal"),
        ("inlet", {"hydraulics": {"type": "flux", "function": "constant"}}, "inlet group's hydraulics"),
        ("outlet", {"label": None}, "outlet group has no label"),
    ],
)
def test_template_coupling_groups_are_checked_not_switched(
    config: dict[str, Any],
    raft_template: Path,
    end: str,
    change: dict[str, Any],
    match: str,
) -> None:
    """A template whose well groups aren't set up for the coupling is a ConfigError; tango never switches them."""
    template = yaml.safe_load(raft_template.read_text(encoding="utf-8"))
    group = next(g for g in template["boundary_conditions"] if g.get("well") == [0, end])
    for key, value in change.items():
        if value is None:
            group.pop(key, None)
        else:
            group[key] = value
    raft_template.write_text(yaml.safe_dump(template), encoding="utf-8")
    with pytest.raises(ConfigError, match=match):
        Workflow(config)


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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a profile the loop's friction is unknown, so sizing the startup pump on it names the way out."""

    def no_profile(self: object) -> LoopTrialDiagnostics:
        del self
        return LoopTrialDiagnostics()

    monkeypatch.setattr(raft_backend.RaftBackend, "diagnostics", no_profile)
    with pytest.raises(ConfigError, match="no well profile.*startup_pump_sizing"):
        _run(config, num_tsteps=1)
