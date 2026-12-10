# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RevORC's module entry, registered under ``tango.modules`` as ``revorc`` in ``pyproject.toml``.

TANGO finds it by that name, in its own process or through the server (``serve.py``), which
builds its sessions from the same entry.
"""

from __future__ import annotations

from tango_module_sdk.modules import SurfacePlantModule
from tango_revorc_module.plant import MODEL_NAME, RevOrcPlant

REVORC = SurfacePlantModule(name=MODEL_NAME, create=RevOrcPlant)
"""RevORC as a surface-plant module; ``create`` takes the folder of its module configs."""
