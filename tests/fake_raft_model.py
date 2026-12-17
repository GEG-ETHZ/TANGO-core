# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""A stand-in for RAFT's ``geg_raft.api.RaftModel``, for tests of tango's side of the coupling.

``FakeRaftModel`` honors RAFT's coupling contract (each ``solve`` starts
from the last accepted time; ``get_fresh`` accepts the pending trial) with a
trivial physics stand-in, so tests need neither RAFT nor its mesh.
Installed by the ``fake_raft`` fixture in ``tests/conftest.py`` (and in ``modules/raft/tests/conftest.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

import yaml

_ROOT = Path(__file__).resolve().parents[1]
RAFT_TEMPLATE_DIR = _ROOT / "modules" / "raft" / "templates"
"""The RAFT module's template folder."""
RAFT_TEMPLATE_NAME = "config_example_AGS_coupled_single.yaml"
"""The RAFT example's template, as a scenario names it."""
RAFT_TEMPLATE = RAFT_TEMPLATE_DIR / RAFT_TEMPLATE_NAME
"""The RAFT example's template file."""
RAFT_MODULE_NAME = "raft"
"""The name the RAFT module registers under the ``tango.modules`` entry-point group."""

FAKE_HEATING_K = 60.0
"""Temperature rise (K) ``FakeRaftModel`` gives the fluid."""
FAKE_PRESSURE_GAIN_PA = 1.0e6
"""Pressure rise (Pa) ``FakeRaftModel`` gives the fluid."""


@dataclass
class FakeStepStats:
    """Stands in for ``geg_raft.subsurface.StepStats``: one internal timestep spanning the whole trial."""

    attempts: int = 1
    cut_extrapolation: int = 0
    cut_newton: int = 0
    constraint_switches: int = 0
    dt_min_proceeds: int = 0
    dt_accepted: list[float] = field(default_factory=list)
    wall_time: float = 0.0

    @property
    def accepted_steps(self) -> int:
        """Number of internal timesteps taken."""
        return len(self.dt_accepted)


FAKE_REYNOLDS = 1.0e5
"""Reynolds number ``FakeRaftModel`` reports in every well element."""
FAKE_HEAT_TRANSFER_COEFFICIENT = 100.0
"""Well-to-rock heat transfer coefficient (W/(m^2 K)) ``FakeRaftModel`` reports in every well element."""


@dataclass
class FakeWellProfile:
    """Stands in for ``geg_raft.postprocessing.WellProfile``: a node at each alignment point, an element between."""

    s: list[float]
    p: list[float]
    T: list[float]
    s_mid: list[float]
    q: list[float]
    reynolds: list[float]
    heat_transfer_coefficient: list[float]


class FakeTimestepError(RuntimeError):
    """Stands in for ``geg_raft.subsurface.TimestepError``."""


class FakeRaftModel:
    """A RAFT stand-in: outlet = inlet + fixed heating and pressure gain; enforces the coupling contract."""

    instances: ClassVar[list[FakeRaftModel]] = []
    flow_factor: ClassVar[float] = 1.0
    outlet_temperature_k: ClassVar[float | None] = None
    fail: ClassVar[bool] = False
    dt_min_proceeds: ClassVar[int] = 0

    def __init__(self, config_name: str, t_start: float, config_dir: Path, verbosity: str) -> None:
        """Read the config tango wrote, as RAFT would, and keep the verbosity it was given."""
        self.verbosity = verbosity
        self.config: dict[str, Any] = yaml.safe_load(
            (Path(config_dir) / config_name).read_text(encoding="utf-8"),
        )
        self.config_name = config_name
        groups = {tuple(g["well"]): g for g in self.config["boundary_conditions"] if "well" in g}
        self.inlet_label = groups[(0, "inlet")]["label"]
        self.outlet_label = groups[(0, "outlet")]["label"]
        self.accepted_time = t_start
        self.pending_time: float | None = None
        self.solves: list[tuple[float, float]] = []
        self.accepted_times: list[float] = []
        self.solve_stats = FakeStepStats()
        alignment = self.config["mesh"]["wells"][0]["alignment"]
        segment_lengths = [math.dist(start, end) for start, end in alignment]
        self.s_nodes = [0.0]
        for length in segment_lengths:
            self.s_nodes.append(self.s_nodes[-1] + length)
        self.pending_profile: FakeWellProfile | None = None
        self.accepted_profile: FakeWellProfile | None = None
        FakeRaftModel.instances.append(self)

    def solve(
        self,
        t_start: float,
        t_end: float,
        bcs: dict[str, dict[str, float]],
    ) -> dict[str, dict[str, Any]]:
        """Return the stand-in outlet; a trial must start from the accepted state, and a failed one leaves none pending."""
        assert t_start == self.accepted_time, "a trial must start from the accepted state"
        self.pending_time = None
        if FakeRaftModel.fail:
            raise FakeTimestepError("forced")
        self.solves.append((t_start, t_end))
        self.pending_time = t_end
        self.solve_stats = FakeStepStats(
            dt_min_proceeds=FakeRaftModel.dt_min_proceeds,
            dt_accepted=[t_end - t_start],
        )
        # Mass flow and temperature are set at the inlet, pressure at the
        # outlet; the fake solves for the inlet pressure (outlet minus a fixed
        # gain), the outlet temperature (inlet plus a fixed heating) and the
        # outlet flow (the inlet's, scaled by flow_factor to fake a loss).
        inlet = bcs[self.inlet_label]
        q = inlet["q"]
        P_out = bcs[self.outlet_label]["p"]
        P_in = P_out - FAKE_PRESSURE_GAIN_PA
        T_out = FakeRaftModel.outlet_temperature_k or inlet["T"] + FAKE_HEATING_K
        s_nodes = self.s_nodes
        fractions = [x / s_nodes[-1] for x in s_nodes]
        n_elements = len(s_nodes) - 1
        self.pending_profile = FakeWellProfile(
            s=list(s_nodes),
            p=[P_in + f * (P_out - P_in) for f in fractions],
            T=[inlet["T"] + f * (T_out - inlet["T"]) for f in fractions],
            s_mid=[(a + b) / 2 for a, b in zip(s_nodes, s_nodes[1:], strict=False)],
            q=[q] * n_elements,
            reynolds=[FAKE_REYNOLDS] * n_elements,
            heat_transfer_coefficient=[FAKE_HEAT_TRANSFER_COEFFICIENT] * n_elements,
        )
        return {
            self.inlet_label: {"p": P_in, "T": inlet["T"], "q": q, "mode": "flux"},
            self.outlet_label: {
                "p": P_out,
                "T": T_out,
                "q": -q * FakeRaftModel.flow_factor,
                "mode": "pressure",
            },
        }

    def get_fresh(self) -> None:
        """Accept the pending trial; without one, raise ``RuntimeError`` as RAFT does."""
        if self.pending_time is None:
            raise RuntimeError("No trial state to accept: call solve before each get_fresh.")
        self.accepted_time = self.pending_time
        self.accepted_times.append(self.accepted_time)
        self.pending_time = None
        self.accepted_profile = self.pending_profile

    def well_profiles(self) -> list[FakeWellProfile]:
        """The pending trial's profile, else the last accepted one: linear in distance from inlet to outlet."""
        profile = self.pending_profile if self.pending_time is not None else self.accepted_profile
        assert profile is not None, "no solve yet"
        return [profile]
