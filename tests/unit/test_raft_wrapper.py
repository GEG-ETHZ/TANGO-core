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

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from external_model_examples import in_process_modules
from fake_raft_model import (
    RAFT_MODULE_NAME,
    RAFT_TEMPLATE,
    RAFT_TEMPLATE_NAME,
    FakeRaftModel,
    FakeTimestepError,
)

from tango_core.components.well.grouped_subsurface import ExternalLoopSubsurface
from tango_core.core.errors import ConfigError, ConvergenceError
from tango_core.external import module_log_levels
from tango_core.external.module_servers import using_modules
from tango_core.workflows.workflow import Workflow
from tango_module_sdk.contract.envelope import LogLevel

raft_backend = pytest.importorskip(
    "tango_raft_module.backend",
    reason="the RAFT module (modules/raft) is not installed",
)

_ROOT = Path(__file__).resolve().parents[2]
_RAFT_CONFIG = _ROOT / "templates" / "AGS_ORC_electric_raft.yml"
_YEAR_SECONDS = 31_536_000.0


@pytest.fixture
def fake_raft(monkeypatch: pytest.MonkeyPatch) -> type[FakeRaftModel]:
    """Use ``FakeRaftModel`` instead of RAFT (reset), and run from the repository root (RAFT template paths)."""
    FakeRaftModel.instances = []
    FakeRaftModel.flow_factor = 1.0
    FakeRaftModel.outlet_temperature_k = None
    FakeRaftModel.fail = False
    FakeRaftModel.dt_min_proceeds = 0
    monkeypatch.setattr(raft_backend, "raft_model_class", lambda: FakeRaftModel)
    monkeypatch.setattr(raft_backend, "raft_timestep_error", lambda: FakeTimestepError)
    monkeypatch.chdir(_ROOT)
    return FakeRaftModel


@pytest.fixture
def raft_template(tmp_path: Path) -> Path:
    """A copy of the example's RAFT template, under its own name, pointing at a stand-in mesh file."""
    template = yaml.safe_load(RAFT_TEMPLATE.read_text(encoding="utf-8"))
    (tmp_path / "mesh.msh").write_text("stand-in mesh: FakeRaftModel never reads it\n", encoding="utf-8")
    template["mesh"]["file"] = "mesh.msh"
    path = tmp_path / RAFT_TEMPLATE_NAME
    path.write_text(yaml.safe_dump(template), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _use_fake_raft(fake_raft: type[FakeRaftModel], raft_template: Path) -> Iterator[None]:
    """Every test here runs against ``FakeRaftModel`` in TANGO's process, on ``raft_template``'s folder."""
    del fake_raft
    with using_modules(in_process_modules(RAFT_MODULE_NAME, raft_template.parent)):
        yield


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


def test_step_accepted_at_timestep_min_above_tolerance_raises(config: dict[str, Any]) -> None:
    """A step RAFT accepted at ``timestep_min`` despite its error is a ConvergenceError, not a silent pass."""
    FakeRaftModel.dt_min_proceeds = 1
    with pytest.raises(ConvergenceError, match="timestep_min"):
        _run(config, num_tsteps=1)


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
