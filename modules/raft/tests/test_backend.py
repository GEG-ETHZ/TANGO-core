# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``RaftBackend`` on TANGO's fake RAFT: the contract's messages, the SDK's errors, RAFT's verbosity."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml
from fake_raft_model import FakeRaftModel

from tango_module_sdk.contract.envelope import ModelConfigurationError, ModelConvergenceError
from tango_module_sdk.contract.subsurface_loop import (
    InjectionWellheadInputs,
    LoopGeometry,
    LoopSettings,
    LoopSetup,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    ProductionWellheadInputs,
    SiteSetting,
)
from tango_raft_module.backend import (
    COUNT_UNIT,
    MASS_RATE_REL_TOL,
    RaftBackend,
    RaftVerbosity,
    raft_model_class,
)

ONE_YEAR = 31_536_000.0
"""One trial's length (s)."""
GEOMETRY = LoopGeometry(
    injection_length=8000.0,
    horizontal_length=4000.0,
    production_length=8000.0,
    diameter=0.311,
    pipe_roughness=5.5e-5,
)
"""A loop's well, as TANGO describes it; ``describe`` writes its size into the template."""
INPUTS = LoopTrialInputs(
    injection_wellhead=InjectionWellheadInputs(mass_rate=30.0, temperature=323.15),
    production_wellhead=ProductionWellheadInputs(pressure=7.0e6),
)
"""One trial's inputs: the injection's mass rate and temperature, the production pressure."""
PACKAGE_LOGGER = logging.getLogger("tango_raft_module")
"""The logger whose level sets RAFT's verbosity."""


@pytest.fixture
def package_log_level() -> Iterator[None]:
    """Restore the package logger's level after a test sets it."""
    level = PACKAGE_LOGGER.level
    yield
    PACKAGE_LOGGER.setLevel(level)


def described_raft(template: Path) -> tuple[RaftBackend, LoopSettings]:
    """Return RAFT reading ``template``'s folder, described with ``template`` and the example loop, and its settings."""
    backend = RaftBackend(template.parent)
    return backend, backend.describe(LoopSetup(template=template.name, geometry=GEOMETRY))


def started_raft(template: Path, run_dir: Path) -> RaftBackend:
    """Return RAFT on the fake for the example loop, started in ``run_dir``."""
    backend, _ = described_raft(template)
    run_dir.mkdir()
    backend.start(run_dir, None)
    return backend


def test_raft_reports_how_tango_is_to_check_it(raft_template: Path) -> None:
    """RAFT reports its mass tolerance, that it represents liquid only, and its template key for each site setting."""
    _, settings = described_raft(raft_template)

    assert settings.mass_rate_rel_tol == MASS_RATE_REL_TOL
    assert settings.liquid_only
    assert set(settings.setting_sources) == set(SiteSetting)
    assert settings.setting_sources[SiteSetting.ROCK_DENSITY] == "material.solid.density"


def test_diagnostics_report_the_last_trials_statistics_and_well_profile(
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
    tmp_path: Path,
) -> None:
    """After a trial, the backend reports RAFT's statistics and its profile along the well for that trial."""
    backend = started_raft(raft_template, tmp_path / "run")
    backend.trial(0.0, ONE_YEAR, INPUTS)

    diagnostics = backend.diagnostics()

    model = fake_raft.instances[0]
    (profile,) = model.well_profiles()
    statistics = diagnostics.statistics
    assert statistics["accepted_steps"].value == model.solve_stats.accepted_steps
    assert statistics["attempts"].value == model.solve_stats.attempts
    assert statistics["dt_min_proceeds"].value == model.solve_stats.dt_min_proceeds
    assert {statistic.unit for statistic in statistics.values()} == {COUNT_UNIT}
    well = diagnostics.well_profile
    assert well is not None
    assert list(well.distance) == pytest.approx(profile.s)
    assert list(well.pressure) == pytest.approx(profile.p)
    assert list(well.temperature) == pytest.approx(profile.T)


def test_diagnostics_arrive_unchanged_through_json(
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
    tmp_path: Path,
) -> None:
    """The message the server sends as JSON validates back to the same values."""
    del fake_raft
    backend = started_raft(raft_template, tmp_path / "run")
    backend.trial(0.0, ONE_YEAR, INPUTS)
    diagnostics = backend.diagnostics()

    assert LoopTrialDiagnostics.model_validate_json(diagnostics.model_dump_json()) == diagnostics


def test_a_trial_raft_cannot_solve_is_the_sdks_convergence_error(
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
    tmp_path: Path,
) -> None:
    """RAFT's TimestepError leaves the module as ``ModelConvergenceError``, which TANGO maps to its own."""
    backend = started_raft(raft_template, tmp_path / "run")
    fake_raft.fail = True

    with pytest.raises(ModelConvergenceError, match="RAFT failed to converge"):
        backend.trial(0.0, ONE_YEAR, INPUTS)


def test_a_missing_template_is_the_sdks_configuration_error(tmp_path: Path) -> None:
    """A template that is not in the template folder is refused at ``describe``, naming it."""
    with pytest.raises(ModelConfigurationError, match="missing.yaml"):
        described_raft(tmp_path / "missing.yaml")


def test_a_template_fluid_without_a_tango_name_is_refused(raft_template: Path) -> None:
    """The module supports only the fluids it can name in TANGO's terms."""
    template = yaml.safe_load(raft_template.read_text(encoding="utf-8"))
    template["material"]["fluid"]["fluid_type"] = "CarbonDioxide"
    raft_template.write_text(yaml.safe_dump(template), encoding="utf-8")

    with pytest.raises(ModelConfigurationError, match="CarbonDioxide"):
        described_raft(raft_template)


def test_missing_raft_gives_the_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the `raft` extra, starting RAFT says how to install it."""
    monkeypatch.setitem(sys.modules, "geg_raft.api", None)

    with pytest.raises(ModelConfigurationError, match="setup-raft"):
        raft_model_class()


@pytest.mark.parametrize(
    ("level", "verbosity"),
    [(logging.DEBUG, "full"), (logging.INFO, "lite"), (logging.WARNING, "quiet")],
)
@pytest.mark.usefixtures("package_log_level")
def test_rafts_verbosity_follows_the_packages_log_level(
    fake_raft: type[FakeRaftModel],
    raft_template: Path,
    tmp_path: Path,
    level: int,
    verbosity: RaftVerbosity,
) -> None:
    """DEBUG shows all RAFT prints, INFO a line per internal timestep, anything higher nothing."""
    PACKAGE_LOGGER.setLevel(level)

    started_raft(raft_template, tmp_path / "run")

    assert fake_raft.instances[0].verbosity == verbosity
