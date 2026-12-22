# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A module's log level, set for one call into its model, in TANGO's process or on its server.

A module logs through the logger of its package: the top-level package that defines its model's
class (``my_loop_module`` for a model defined there), as Python's logging convention has it. TANGO sets that
logger's level around each call into the model and restores it afterwards, so the level TANGO asks
for holds for the module alone, whatever TANGO's own level, and the SDK's server can serve sessions
with different levels one call at a time. Nothing here imports FastAPI or tango-core.
"""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager

from tango_module_sdk.contract.envelope import LogLevel


def module_logger(model: object) -> logging.Logger:
    """Return the logger of the package that defines ``model``'s class."""
    package, _, _ = type(model).__module__.partition(".")
    return logging.getLogger(package)


@contextmanager
def logging_at(model: object, level: LogLevel | None) -> Generator[None]:
    """Set ``model``'s package logger to ``level`` inside the block; ``None`` leaves it as it is."""
    if level is None:
        yield
        return
    logger = module_logger(model)
    previous = logger.level
    logger.setLevel(level.value)
    try:
        yield
    finally:
        logger.setLevel(previous)
