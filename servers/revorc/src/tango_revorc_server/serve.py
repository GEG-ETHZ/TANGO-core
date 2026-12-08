# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``tango-revorc-serve``: serve RevORC as a surface-plant module over the universal connector's REST API.

Each session gets its own ``RevOrcPlant`` reading the module config TANGO names from the
config folder. The server listens on the local machine only by default and has no
authentication.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from tango_revorc_server.plant import MODEL_NAME, RevOrcPlant
from tango_universal_connector.contract.surface_plant import SURFACE_PLANT
from tango_universal_connector.server import create_app

DEFAULT_CONFIG_DIR = Path("configs")
"""The module configs, relative to where the server starts."""
DEFAULT_HOST = "127.0.0.1"
"""Listen on the local machine only."""
DEFAULT_PORT = 8766
"""One above the RAFT server's port, so both can run side by side."""

logger = logging.getLogger(__name__)


def revorc_app(config_dir: Path) -> FastAPI:
    """Return the server for RevORC reading module configs from ``config_dir``; each session gets its own."""
    return create_app(lambda: RevOrcPlant(config_dir), model_name=MODEL_NAME, contract=SURFACE_PLANT)


def argument_parser() -> argparse.ArgumentParser:
    """Return the command's argument parser."""
    parser = argparse.ArgumentParser(
        prog="tango-revorc-serve",
        description="Serve RevORC as a surface-plant module over TANGO's universal connector.",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=DEFAULT_CONFIG_DIR,
        help=f"Folder of the module configs TANGO may name (default {DEFAULT_CONFIG_DIR}).",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"Address to listen on (default {DEFAULT_HOST}).",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port (default {DEFAULT_PORT}).")
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Check the config folder, then serve RevORC until interrupted."""
    parser = argument_parser()
    arguments = parser.parse_args(argv)
    config_dir = Path(arguments.config_dir).resolve()
    if not config_dir.is_dir():
        parser.error(f"Config folder {config_dir} not found.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-8s %(name)s  %(message)s")
    logger.info(
        "Serving RevORC with configs from %s on http://%s:%d",
        config_dir,
        arguments.host,
        arguments.port,
    )
    uvicorn.run(revorc_app(config_dir), host=arguments.host, port=arguments.port, log_level="info")
