# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``tango-universal-connector-serve-raft``: serve RAFT, run in this process, over the REST API.

Each session gets its own ``RaftBackend`` reading the given template, so RAFT runs here
exactly as it does inside TANGO, and a TANGO run with ``raft.server_url`` set reaches it
over HTTP. The server listens on the local machine only and has no authentication.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, cast, get_args

import uvicorn
from fastapi import FastAPI

from tango_core.external.raft_wrapper import RaftBackend
from tango_module_sdk.contract.subsurface_loop import SUBSURFACE_LOOP
from tango_module_sdk.server import create_app
from tango_universal_connector.errors import tango_error_kind

RaftVerbosity = Literal["quiet", "lite", "full"]
"""RAFT's own console output."""
DEFAULT_HOST = "127.0.0.1"
"""Listen on the local machine only."""
DEFAULT_PORT = 8765
"""The port the demo uses."""

logger = logging.getLogger(__name__)


def raft_app(template: Path, verbosity: RaftVerbosity) -> FastAPI:
    """Return the reference server for RAFT reading ``template``; each session gets its own RAFT."""
    return create_app(
        lambda: RaftBackend(template=str(template), verbosity=verbosity),
        model_name="RAFT",
        contract=SUBSURFACE_LOOP,
        classify_error=tango_error_kind,
    )


def argument_parser() -> argparse.ArgumentParser:
    """Return the command's argument parser."""
    parser = argparse.ArgumentParser(
        prog="tango-universal-connector-serve-raft",
        description="Serve RAFT over the TANGO connector prototype's REST API.",
    )
    parser.add_argument("--template", type=Path, required=True, help="RAFT config template, with its mesh.")
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"Address to listen on (default {DEFAULT_HOST}).",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port (default {DEFAULT_PORT}).")
    parser.add_argument(
        "--verbosity",
        choices=get_args(RaftVerbosity),
        default="quiet",
        help="RAFT's own console output (default quiet).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Check the template, then serve RAFT until interrupted."""
    parser = argument_parser()
    arguments = parser.parse_args(argv)
    template = Path(arguments.template).resolve()
    if not template.is_file():
        parser.error(f"RAFT template {template} not found.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-8s %(name)s  %(message)s")
    logger.info("Serving RAFT from %s on http://%s:%d", template, arguments.host, arguments.port)
    app = raft_app(template, cast("RaftVerbosity", arguments.verbosity))
    uvicorn.run(app, host=arguments.host, port=arguments.port, log_level="info")
