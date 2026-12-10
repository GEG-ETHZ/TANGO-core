# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Serve the stand-in loop as a module's server would, for the tests of TANGO's module launcher.

``python tests/serve_stand_in_loop.py --template-dir FOLDER --port PORT``: the stand-in loop
(``stand_in_modules``) on the SDK's subsurface-loop server, on this machine. Like a module server,
it refuses a template folder that does not exist, and exits before it listens.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn
from stand_in_modules import stand_in_loop

from tango_module_sdk.server import create_subsurface_loop_app

MISSING_TEMPLATE_DIR_EXIT_CODE = 3
"""The exit code when the template folder does not exist."""


def main() -> None:
    """Serve the stand-in loop on the port given, after checking its template folder exists."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    template_dir: Path = args.template_dir
    if not template_dir.is_dir():
        print(f"stand-in loop: template folder {template_dir} not found", file=sys.stderr)
        sys.exit(MISSING_TEMPLATE_DIR_EXIT_CODE)
    app = create_subsurface_loop_app(lambda: stand_in_loop(template_dir), "stand-in loop")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
