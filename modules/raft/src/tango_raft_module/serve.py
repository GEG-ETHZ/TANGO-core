# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``tango-raft-serve``: serve RAFT as a subsurface-loop module over the contract's REST API.

Each session gets its own RAFT, built by RAFT's module entry (``RAFT``) from the given template,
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

DEFAULT_HOST = "127.0.0.1"
"""Listen on the local machine only."""
DEFAULT_PORT = 8765
"""One below the RevORC server's port, so both can run side by side."""
LOG_LEVELS = ("DEBUG", "INFO", "WARNING")
"""The log levels the command offers; DEBUG shows RAFT's full output, WARNING none of it."""

logger = logging.getLogger(__name__)


def raft_app(template: Path) -> FastAPI:
    """Return the server for RAFT reading ``template``; each session gets its own RAFT."""
    return create_subsurface_loop_app(lambda: RAFT.create(template), model_name=RAFT.name)


def argument_parser() -> argparse.ArgumentParser:
    """Return the command's argument parser."""
    parser = argparse.ArgumentParser(
        prog="tango-raft-serve",
        description="Serve RAFT as a subsurface-loop module over TANGO's universal connector.",
    )
    parser.add_argument("--template", type=Path, required=True, help="RAFT config template, with its mesh.")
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
    """Check the template, then serve RAFT until interrupted."""
    parser = argument_parser()
    arguments = parser.parse_args(argv)
    template = Path(arguments.template).resolve()
    if not template.is_file():
        parser.error(f"RAFT template {template} not found.")
    logging.basicConfig(
        level=arguments.log_level,
        format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
    )
    logger.info("Serving RAFT from %s on http://%s:%d", template, arguments.host, arguments.port)
    uvicorn.run(raft_app(template), host=arguments.host, port=arguments.port, log_level="info")
