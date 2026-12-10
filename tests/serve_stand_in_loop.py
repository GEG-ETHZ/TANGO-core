# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Serve the stand-in loop as a module's server would, for the tests of TANGO's module launcher.

``python tests/serve_stand_in_loop.py --module-config FILE --port PORT``: the stand-in loop
(``stand_in_modules``) on the SDK's subsurface-loop server, on this machine. Like a module that
reads its config, it refuses a config file that does not exist, and exits before it listens.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn
from stand_in_modules import stand_in_loop

from tango_module_sdk.server import create_subsurface_loop_app

MISSING_CONFIG_EXIT_CODE = 3
"""The exit code when the module config file does not exist."""


def main() -> None:
    """Serve the stand-in loop on the port given, after checking its config file exists."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module-config", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    module_config: Path = args.module_config
    if not module_config.is_file():
        print(f"stand-in loop: module config {module_config} not found", file=sys.stderr)
        sys.exit(MISSING_CONFIG_EXIT_CODE)
    app = create_subsurface_loop_app(lambda: stand_in_loop(module_config), "stand-in loop")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
