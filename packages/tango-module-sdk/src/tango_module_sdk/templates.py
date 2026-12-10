# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A module's template folder: where the files TANGO names (``LoopSetup.template``, ``PlantSetup.template``) are.

A module is built with its template folder (``modules/<module>/templates/`` in TANGO's
repository; a server gets it with ``--template-dir``), and each session names one file in it.
The contract already refuses absolute names and ``..``; ``template_file`` also refuses a name
that leads out of the folder through a link, and one that is not there. Its messages reach
the client, so they name the template but never the server's folder.
"""

from __future__ import annotations

from pathlib import Path

from tango_module_sdk.contract.envelope import ModelConfigurationError


def template_file(template_dir: Path, template: str) -> Path:
    """Return the file ``template`` names in ``template_dir``.

    Raises:
        ModelConfigurationError: The file is outside the folder, or not there.
    """
    folder = template_dir.resolve()
    path = (folder / template).resolve()
    if not path.is_relative_to(folder):
        raise ModelConfigurationError(f"The template {template!r} leads out of the module's template folder.")
    if not path.is_file():
        raise ModelConfigurationError(f"There is no template {template!r} in the module's template folder.")
    return path
