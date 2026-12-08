# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The subsurface-loop contract: TANGO's loop messages inside the shared envelope.

The loop's own messages (``LoopGeometry``, ``LoopSettings``, ``LoopTrialInputs``,
``LoopTrialResult``) are TANGO-core's, used unchanged, so the API and the in-process path
validate the same values with the same rules. This module imports tango-core, so it belongs
to TANGO's side and to servers that run TANGO's own backends (RAFT's); the envelope itself is
``tango_module_sdk.contract.envelope``.
"""

from __future__ import annotations

from tango_core.external.loop_messages import LoopGeometry, LoopSettings, LoopTrialInputs, LoopTrialResult
from tango_module_sdk.contract.envelope import (
    TIME_REL_TOL,
    CommitRequest,
    ContractSpec,
    ErrorKind,
    ErrorResponse,
    ServiceInfo,
    SessionCreated,
    SessionStatus,
    TrialMode,
    TrialRequest,
    TrialResponse,
)

__all__ = [
    "CONTRACT",
    "CONTRACT_VERSION",
    "SUBSURFACE_LOOP",
    "TIME_REL_TOL",
    "CommitRequest",
    "ErrorKind",
    "ErrorResponse",
    "LoopSessionCreated",
    "LoopTrialRequest",
    "LoopTrialResponse",
    "ServiceInfo",
    "SessionStatus",
]

SUBSURFACE_LOOP = ContractSpec(
    name="subsurface-loop",
    version="1",
    trial_mode=TrialMode.REPEATABLE,
    setup=LoopGeometry,
    settings=LoopSettings,
    inputs=LoopTrialInputs,
    result=LoopTrialResult,
)
"""A loop of wells through the rock, as RAFT models it: trials from the committed state, then a commit."""
CONTRACT = SUBSURFACE_LOOP.name
"""The contract's name."""
CONTRACT_VERSION = SUBSURFACE_LOOP.version
"""The contract's version; a server and a client must speak the same one."""

LoopSessionCreated = SessionCreated[LoopSettings]
"""A new session and the loop model's effective settings."""
LoopTrialRequest = TrialRequest[LoopTrialInputs]
"""One trial of the loop from the committed state."""
LoopTrialResponse = TrialResponse[LoopTrialResult]
"""The loop's result of one trial."""
