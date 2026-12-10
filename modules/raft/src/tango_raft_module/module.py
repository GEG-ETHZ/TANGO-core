# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RAFT's module entry, registered under ``tango.modules`` as ``raft`` in ``pyproject.toml``.

TANGO finds it by that name, in its own process or through the server (``serve.py``), which
builds its sessions from the same entry.
"""

from __future__ import annotations

from tango_module_sdk.modules import SubsurfaceLoopModule
from tango_raft_module.backend import RaftBackend

MODEL_NAME = "RAFT"
"""The model's name in TANGO's messages."""

RAFT = SubsurfaceLoopModule(name=MODEL_NAME, create=RaftBackend)
"""RAFT as a subsurface-loop module; ``create`` takes the path of a RAFT template."""
