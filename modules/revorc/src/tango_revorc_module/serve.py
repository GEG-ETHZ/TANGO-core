# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``tango-revorc-serve``: serve RevORC as a surface-plant module over the universal connector's REST API.

Each session gets its own plant, built by RevORC's module entry (``REVORC``), reading the
template TANGO names from the template folder. The server listens on the local machine only
by default and has no authentication.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from tango_module_sdk.server import create_surface_plant_app
from tango_revorc_module.module import REVORC

DEFAULT_TEMPLATE_DIR = Path("templates")
"""The templates, relative to where the server starts."""
DEFAULT_HOST = "127.0.0.1"
"""Listen on the local machine only."""
DEFAULT_PORT = 8766
"""One above the RAFT server's port, so both can run side by side."""

logger = logging.getLogger(__name__)


def revorc_app(template_dir: Path) -> FastAPI:
    """Return the server for RevORC reading templates from ``template_dir``; each session gets its own."""
    return create_surface_plant_app(lambda: REVORC.create(template_dir), model_name=REVORC.name)


def argument_parser() -> argparse.ArgumentParser:
    """Return the command's argument parser."""
    parser = argparse.ArgumentParser(
        prog="tango-revorc-serve",
        description="Serve RevORC as a surface-plant module over TANGO's universal connector.",
    )
    parser.add_argument(
        "--template-dir",
        type=Path,
        default=DEFAULT_TEMPLATE_DIR,
        help=f"Folder of the templates TANGO may name (default {DEFAULT_TEMPLATE_DIR}).",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"Address to listen on (default {DEFAULT_HOST}).",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port (default {DEFAULT_PORT}).")
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Check the template folder, then serve RevORC until interrupted."""
    parser = argument_parser()
    arguments = parser.parse_args(argv)
    template_dir = Path(arguments.template_dir).resolve()
    if not template_dir.is_dir():
        parser.error(f"Template folder {template_dir} not found.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-8s %(name)s  %(message)s")
    logger.info(
        "Serving RevORC with templates from %s on http://%s:%d",
        template_dir,
        arguments.host,
        arguments.port,
    )
    uvicorn.run(revorc_app(template_dir), host=arguments.host, port=arguments.port, log_level="info")
