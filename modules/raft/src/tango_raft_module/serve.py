# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``tango-raft-serve``: serve RAFT as a subsurface-loop module over the contract's REST API.

Each session gets its own RAFT, built by RAFT's module entry (``RAFT``) reading the template TANGO
names from the template folder,
so RAFT runs here exactly as it does in TANGO's process. The log level sets RAFT's own console
output (``backend.raft_verbosity``). The server listens on the local machine only by default and
has no authentication.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from tango_module_sdk.server import create_subsurface_loop_app
from tango_raft_module.module import RAFT

DEFAULT_TEMPLATE_DIR = Path("templates")
"""The templates, relative to where the server starts."""
DEFAULT_HOST = "127.0.0.1"
"""Listen on the local machine only."""
DEFAULT_PORT = 8765
"""One below the RevORC server's port, so both can run side by side."""
LOG_LEVELS = ("DEBUG", "INFO", "WARNING")
"""The log levels the command offers; DEBUG shows RAFT's full output, WARNING none of it."""

logger = logging.getLogger(__name__)


def raft_app(template_dir: Path) -> FastAPI:
    """Return the server for RAFT reading templates from ``template_dir``; each session gets its own RAFT."""
    return create_subsurface_loop_app(lambda: RAFT.create(template_dir), model_name=RAFT.name)


def argument_parser() -> argparse.ArgumentParser:
    """Return the command's argument parser."""
    parser = argparse.ArgumentParser(
        prog="tango-raft-serve",
        description="Serve RAFT as a subsurface-loop module over TANGO's universal connector.",
    )
    parser.add_argument(
        "--template-dir",
        type=Path,
        default=DEFAULT_TEMPLATE_DIR,
        help=f"Folder of the RAFT templates TANGO may name, with their meshes (default {DEFAULT_TEMPLATE_DIR}).",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"Address to listen on (default {DEFAULT_HOST}).",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port (default {DEFAULT_PORT}).")
    parser.add_argument(
        "--log-level",
        choices=LOG_LEVELS,
        default="INFO",
        help="Log level; it also sets RAFT's console output: DEBUG full, INFO lite, WARNING quiet (default INFO).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Check the template folder, then serve RAFT until interrupted."""
    parser = argument_parser()
    arguments = parser.parse_args(argv)
    template_dir = Path(arguments.template_dir).resolve()
    if not template_dir.is_dir():
        parser.error(f"Template folder {template_dir} not found.")
    logging.basicConfig(
        level=arguments.log_level,
        format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
    )
    logger.info(
        "Serving RAFT with templates from %s on http://%s:%d",
        template_dir,
        arguments.host,
        arguments.port,
    )
    uvicorn.run(raft_app(template_dir), host=arguments.host, port=arguments.port, log_level="info")
