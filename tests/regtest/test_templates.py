# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Full-length regression coverage for every ``templates/*.yml`` file.

Companion to ``test_lcoe_regression.py``: that file owns detailed,
topology-specific injection-well/reservoir/surface physics checks for
``hydro_sf_electric.yml`` (the flagship config other apps/tests build on)
plus smoke-level/structural checks of ``AGS_direct_heat.yml``. This file's
job is the golden-value regression check for EVERY ``templates/``
YAML, including those two -- one consistent pattern, run for each config's
own real ``sim_config.num_tsteps`` (never a reduced smoke count):

- Injection well heats the fluid going down (``T_outlet > T_inlet``) and
  hydrostatic gain dominates friction loss (``P_outlet > P_inlet``).
- The surface plant's relevant net output (``net_power_W`` for
  ``main_product: electricity``, ``net_thermal_W`` for ``main_product: heat``)
  is positive at every timestep past the known t=0 cold-start transient
  (see ``SystemBCIteration._seed_circuit_inlet``'s docstring).
- That net output also changes over the run: a run that never advances
  simulated time repeats one timestep's values, and a golden LCOE recorded
  from it would pass the check below while locking in the wrong answer.
- ``economic.state.LCOE`` matches a committed golden snapshot (``rel=1e-6``:
  with the exact ``HEOS`` CoolProp backend, reruns on one machine agree to
  within 2e-11 relative, so this leaves room for platform differences while
  still catching any real change). This is a self-consistency check against
  tango's own prior output, not a comparison against any other
  implementation.

Marked ``@pytest.mark.slow`` (full-length runs) -- run explicitly with
``just test --templates`` or ``just test --all``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tango_core.components.well.grouped_subsurface import NumericalGroupedSubsurface
from tango_core.core.errors import InvalidPowerStateError, SaturationError
from tango_core.workflows.workflow import Workflow

TEMPLATES_DIR = Path(__file__).parents[2] / "templates"


def _fails_before_the_end(error: type[Exception], how: str) -> Any:
    """A template whose design point fails part-way through its run (``.agent/FINDINGS.md`` F29).

    Its golden is NaN until the design point is re-optimized and the
    template runs to the end again.
    """
    return pytest.mark.xfail(raises=error, strict=True, reason=f"{how}; re-optimize the design point (F29)")


# (filename, golden LCOE)
# Values captured by actually running each config at its own
# sim_config.num_tsteps -- see this module's own docstring for how/why.
_CONFIGS: list[Any] = [
    ("AGS_direct_heat.yml", 0.7191321530423379),
    ("AGS_ORC_electric.yml", 2.061905093287347),
    ("AGS_ORC_electric_grouped_subsurface.yml", 3.4193617636891585),
    ("AGS_ORC_electric_raft.yml", 2.12360622207039),
    ("CO2_AGS_direct_heat.yml", 0.38844042532415946),
    ("CO2_AGS_electric.yml", 1.6625122145149076),
    ("CO2_AGS_ORC_electric.yml", 4.038549428101339),
    ("CO2_EGS_direct_heat.yml", 0.1462304427776843),
    pytest.param(
        "CO2_EGS_electric.yml",
        float("nan"),
        marks=_fails_before_the_end(
            SaturationError,
            "the produced CO2 nears saturation in the well in year 16",
        ),
    ),
    pytest.param(
        "CO2_EGS_ORC_electric.yml",
        float("nan"),
        marks=_fails_before_the_end(InvalidPowerStateError, "orc_feed_pump would generate power in year 21"),
    ),
    ("CPG_direct_heat.yml", 0.056466163448062386),
    ("CPG_electric.yml", 0.3038099358259784),
    ("EGS_direct_heat.yml", 0.05510589006147014),
    pytest.param(
        "EGS_electric.yml",
        float("nan"),
        marks=_fails_before_the_end(InvalidPowerStateError, "condensate_pump would generate power in year 8"),
    ),
    ("hydro_df_electric.yml", 0.4236438278706548),
    ("hydro_direct_heat.yml", 0.03600456578455728),
    ("hydro_ORC_electric.yml", 0.32694303779297584),
    ("hydro_sf_electric.yml", 0.47191635645469593),
    # A change detector only: five-spot economics and well flows are still
    # those of a single doublet (#109), so this LCOE isn't a valid cost.
    ("hydro_sf_electric_5spot.yml", 0.8108358034934499),
]


_IDS = [(c.values if hasattr(c, "values") else c)[0] for c in _CONFIGS]


def test_every_template_is_covered() -> None:
    """Every templates/*.yml is in _CONFIGS above."""
    on_disk = {p.name for p in TEMPLATES_DIR.glob("*.yml")}
    covered = set(_IDS)
    missing = on_disk - covered
    assert not missing, (
        f"templates/ has file(s) with no regression coverage: {sorted(missing)} -- "
        "add each to test_templates.py's _CONFIGS."
    )


def _components(wf: Workflow) -> dict[str, Any]:
    return wf._orchestrator.components  # noqa: SLF001


def _injection_well(comps: dict[str, Any]) -> Any:
    """The injection well: its own component, the first segment of a numerical ``grouped_subsurface``, or
    (for a ``grouped_subsurface`` an external simulator models as a whole) the loop itself.
    """
    entry = next(c for c in comps.values() if c.component_idx == 0)
    return entry.injection_well if isinstance(entry, NumericalGroupedSubsurface) else entry


# Templates whose subsurface needs the optional RAFT dependency group; skipped without it.
_NEEDS_RAFT = {"AGS_ORC_electric_raft.yml"}

# Smallest change, relative to its largest value, that the main output has to
# show between t=1 and the last timestep. A run that never advances time
# repeats its values exactly; a healthy run depletes the resource and changes
# by far more than this.
_MIN_RELATIVE_SPREAD = 1e-2


@pytest.mark.slow
@pytest.mark.parametrize(("filename", "reference_lcoe"), _CONFIGS, ids=_IDS)
def test_template_full_run(
    filename: str,
    reference_lcoe: float,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run one templates/*.yml at its own full sim_config.num_tsteps and check it."""
    if filename in _NEEDS_RAFT:
        pytest.importorskip("geg_raft")
    # RAFT's config template is given relative to the repository root.
    monkeypatch.chdir(TEMPLATES_DIR.parent)
    path = TEMPLATES_DIR / filename
    wf = Workflow.from_file(path)
    wf.run()

    comps = _components(wf)
    inj = _injection_well(comps)
    assert inj.state.T_outlet.get_fresh() > inj.state.T_inlet.get_fresh(), (
        f"{filename}: injection well outlet T should exceed inlet T (geothermal gradient heats downward flow)"
    )
    assert inj.state.P_outlet.get_fresh() > inj.state.P_inlet.get_fresh(), (
        f"{filename}: injection well outlet P should exceed inlet P (hydrostatic gain "
        "dominates friction loss)"
    )

    surface = comps["surface"]
    main_product = wf.to_dict()["economic"]["main_product"]
    history = surface.history.net_power_W if main_product == "electricity" else surface.history.net_thermal_W
    # t=0 is a known cold-start transient (circuit seeded at surface_temperature
    # rather than the steady re-injection temperature -- see
    # SystemBCIteration._seed_circuit_inlet's docstring), so check steady-state
    # behavior from t=1 on, same as test_ags_direct_heat_smoke.
    steady_state = history[1:]
    assert all(v > 0 for v in steady_state), (
        f"{filename}: {'net_power_W' if main_product == 'electricity' else 'net_thermal_W'} "
        f"should stay positive past the t=0 cold-start transient: {steady_state}"
    )
    # A run that never advances simulated time repeats one timestep's solution
    # for every year, and a golden LCOE recorded from such a run would still
    # pass the check below. The output has to change over the run.
    spread = max(steady_state) - min(steady_state)
    assert spread > _MIN_RELATIVE_SPREAD * max(abs(v) for v in steady_state), (
        f"{filename}: {'net_power_W' if main_product == 'electricity' else 'net_thermal_W'} "
        f"is constant past t=0, so simulated time may not be advancing: {steady_state}"
    )

    assert wf._economic is not None, f"{filename}: expected an economic: block"  # noqa: SLF001
    lcoe = wf._economic.state.LCOE.get_fresh()  # noqa: SLF001
    # rel=1e-6 was set from reruns on one machine (macOS arm64, which agree to
    # ~2e-11) and hasn't been checked on another platform (e.g. Euler's x86
    # Linux). If a golden fails there by a tiny relative amount, loosen this
    # (e.g. to 1e-4) rather than regolden.
    assert lcoe == pytest.approx(reference_lcoe, rel=1e-6), (
        f"{filename}: LCOE {lcoe} is more than 1e-6 relative off the golden value {reference_lcoe}"
    )
