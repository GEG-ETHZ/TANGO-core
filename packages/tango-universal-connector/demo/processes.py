# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Processes the demos start: a model server while a demo runs, and commands run to their end.

Every process started here is stopped when its context closes, however it closes, so a demo
that fails leaves no server behind.
"""

from __future__ import annotations

import os
import socket
import subprocess
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import httpx

from tango_module_sdk.contract.routes import INFO

LOCALHOST = "127.0.0.1"
"""Where the demos' servers listen."""
SERVER_START_SECONDS = 60.0
"""How long a server may take to start listening."""
STOP_SECONDS = 10.0
"""How long a started process may take to stop before it is killed."""
POLL_SECONDS = 0.5
"""How often to check whether a server listens."""


def stop(process: subprocess.Popen[bytes]) -> None:
    """Stop ``process`` if it still runs: terminate it, and kill it after ``STOP_SECONDS``."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=STOP_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@contextmanager
def started(
    command: Sequence[str],
    log_path: Path,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Generator[subprocess.Popen[bytes], None, None]:
    """Start ``command``, its output in ``log_path``; stop it when the context closes, however it closes."""
    with log_path.open("wb") as log:
        environment = None if env is None else {**os.environ, **env}
        process = subprocess.Popen(
            list(command),
            cwd=cwd,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        yield process
    finally:
        stop(process)


def run_timed(
    command: Sequence[str],
    log_path: Path,
    cwd: Path,
    env: Mapping[str, str] | None = None,
) -> float:
    """Run ``command`` from ``cwd`` to its end, with its output in ``log_path``; return its wall time (s).

    ``env`` adds to the environment the command inherits.

    Raises:
        RuntimeError: The command failed.
    """
    begun = time.monotonic()
    with started(command, log_path, cwd, env) as process:
        exit_code = process.wait()
    if exit_code != 0:
        raise RuntimeError(f"{Path(command[0]).name} failed with code {exit_code}; see {log_path}.")
    return time.monotonic() - begun


def port_in_use(port: int) -> bool:
    """Return whether something already listens on ``port`` of the local machine."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((LOCALHOST, port)) == 0


def wait_until_listening(server: subprocess.Popen[bytes], url: str, log_path: Path, model: str) -> None:
    """Wait until ``server``, serving ``model``, answers at ``url``, and check it is still the one answering.

    Raises:
        RuntimeError: The server stopped, or did not listen within ``SERVER_START_SECONDS``.
    """
    deadline = time.monotonic() + SERVER_START_SECONDS
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"The {model} server stopped with code {server.returncode}; see {log_path}.")
        try:
            httpx.get(f"{url}{INFO.path}", timeout=POLL_SECONDS)
        except httpx.TransportError:
            time.sleep(POLL_SECONDS)
            continue
        if server.poll() is not None:
            raise RuntimeError(f"The {model} server stopped with code {server.returncode}; see {log_path}.")
        return
    raise RuntimeError(f"The {model} server did not listen within {SERVER_START_SECONDS} s; see {log_path}.")


@contextmanager
def serving(command: Sequence[str], port: int, log_path: Path, model: str) -> Generator[str, None, None]:
    """Run the server ``command`` for ``model`` on ``port`` while the context is open; yield its URL.

    Raises:
        RuntimeError: Something already listens on ``port``, such as a server left from an earlier
            run; the demo would otherwise talk to it instead of the server started here.
    """
    if port_in_use(port):
        raise RuntimeError(f"Port {port} is already in use; stop what listens there, or pass another --port.")
    url = f"http://{LOCALHOST}:{port}"
    with started(command, log_path) as server:
        wait_until_listening(server, url, log_path, model)
        yield url
