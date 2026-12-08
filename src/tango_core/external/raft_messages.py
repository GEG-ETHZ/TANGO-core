# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RAFT's diagnostics of one trial as a message: its step statistics and its profile along the well.

``RaftWrapper`` records these values but does not check them: they are RAFT's
interior, not the loop's interface. They travel as a message, like the loop's
own messages, so a backend in another process can send them as JSON and the
wrapper records the same values as from RAFT in its own process.
"""

from __future__ import annotations

from pydantic import BaseModel

from tango_module_sdk.contract.envelope import MESSAGE_CONFIG


class RaftTrialStats(BaseModel):
    """RAFT's own timestepping statistics for one trial (``geg_raft.subsurface.StepStats``)."""

    model_config = MESSAGE_CONFIG

    accepted_steps: int
    """Internal timesteps RAFT took."""
    attempts: int
    """Internal timestep solves, rejected ones included."""
    cut_extrapolation: int
    """Internal timesteps RAFT rejected for temperature extrapolation error."""
    cut_newton: int
    """Internal timesteps RAFT rejected because Newton-Raphson failed."""
    constraint_switches: int
    """Extra solves after a wellbore constraint switched."""
    dt_min_proceeds: int
    """Internal timesteps RAFT accepted at ``timestep_min`` with an error above its tolerance."""
    dt_accepted: tuple[float, ...]
    """Size (s) of each internal timestep RAFT took, in order."""


class RaftWellProfile(BaseModel):
    """RAFT's profile along the well for one trial (``geg_raft.postprocessing.WellProfile``).

    Nodes run from the inlet (injection wellhead) to the outlet (production
    wellhead); there is one element between each pair of nodes.
    """

    model_config = MESSAGE_CONFIG

    s: tuple[float, ...]
    """Distance (m) along the well of each node."""
    p: tuple[float, ...]
    """Pressure (Pa) at each node."""
    T: tuple[float, ...]
    """Temperature (K) at each node."""
    s_mid: tuple[float, ...]
    """Distance (m) along the well of each element's midpoint."""
    q: tuple[float, ...]
    """Mass flow (kg/s) through each element, positive from inlet to outlet."""
    reynolds: tuple[float, ...]
    """Reynolds number of the flow in each element."""
    heat_transfer_coefficient: tuple[float, ...]
    """Well-to-rock heat transfer coefficient (W/(m^2 K)) of each element."""


class RaftTrialDiagnostics(BaseModel):
    """What RAFT reports about one trial beyond the loop's result."""

    model_config = MESSAGE_CONFIG

    stats: RaftTrialStats
    """RAFT's timestepping statistics for the trial."""
    well_profile: RaftWellProfile
    """RAFT's profile along the well at the end of the trial."""
