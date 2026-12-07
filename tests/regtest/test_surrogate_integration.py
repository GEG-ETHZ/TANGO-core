# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The ``raft_surrogate`` variant of ``grouped_subsurface`` against the real RAFT it imitates.

Runs the RAFT example and the surrogate example (the same config but for the variant and its model block)
and compares the loop's yearly production temperature and injection pressure. Skipped unless both the
optional ``raft`` and ``surrogate`` dependency groups are installed. The RAFT run takes about 5 minutes,
so this is marked ``slow``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tango_core.components.well.grouped_subsurface import ExternalGroupedSubsurface
from tango_core.workflows.workflow import Workflow

pytest.importorskip("geg_raft")
pytest.importorskip("raft_ags_surrogate")

_ROOT = Path(__file__).resolve().parents[2]

_TEMPERATURE_TOLERANCE_K = 1.0
"""Yearly production temperature agreement: the larger of this and ``_HEAT_GAIN_TOLERANCE`` of the heat gain."""
_HEAT_GAIN_TOLERANCE = 0.02
_PRESSURE_TOLERANCE_PA = 50_000.0
"""About five times the surrogate's average test error in injection pressure (10 kPa)."""


def _run(filename: str) -> ExternalGroupedSubsurface:
    cfg: dict[str, Any] = yaml.safe_load((_ROOT / "templates" / filename).read_text(encoding="utf-8"))
    wf = Workflow(cfg)
    wf.run()
    loop = wf._orchestrator.components["grouped_subsurface"]  # noqa: SLF001
    assert isinstance(loop, ExternalGroupedSubsurface)
    return loop


@pytest.mark.slow
def test_surrogate_follows_raft_year_by_year(monkeypatch: pytest.MonkeyPatch) -> None:
    """The surrogate's production temperature stays within max(1 K, 2% of the heat gain) of RAFT's, every year."""
    monkeypatch.chdir(_ROOT)
    raft = _run("AGS_ORC_electric_raft.yml").history
    surrogate = _run("AGS_ORC_electric_surrogate.yml").history

    assert len(surrogate.T_outlet) == len(raft.T_outlet) == 25
    for t, (T_raft, T_surrogate) in enumerate(zip(raft.T_outlet, surrogate.T_outlet, strict=True)):
        gain = T_raft - raft.T_inlet[t]
        tolerance = max(_TEMPERATURE_TOLERANCE_K, _HEAT_GAIN_TOLERANCE * gain)
        assert abs(T_surrogate - T_raft) <= tolerance, f"year {t}: {T_surrogate} K vs RAFT's {T_raft} K"
        assert abs(surrogate.P_inlet[t] - raft.P_inlet[t]) <= _PRESSURE_TOLERANCE_PA, f"year {t}"
