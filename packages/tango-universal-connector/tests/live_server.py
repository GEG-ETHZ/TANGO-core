# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Serve an app on a real socket, in a thread of the test process, for tests that need real HTTP.

A model behind it runs in the same process, so a test can still steer it, as with
the profiled stand-in loop's switches, while every request crosses a real connection.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from contextlib import contextmanager

import uvicorn
from fastapi import FastAPI

LOCALHOST = "127.0.0.1"
"""Where the test server listens."""
START_TIMEOUT_SECONDS = 10.0
"""How long the test server may take to start listening."""
POLL_SECONDS = 0.01
"""How often to check whether it listens."""


@contextmanager
def serving(app: FastAPI) -> Generator[str, None, None]:
    """Serve ``app`` on a free local port while the context is open, and yield its base URL."""
    server = uvicorn.Server(uvicorn.Config(app, host=LOCALHOST, port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(f"The test server did not start within {START_TIMEOUT_SECONDS} s.")
        time.sleep(POLL_SECONDS)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://{LOCALHOST}:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=START_TIMEOUT_SECONDS)
