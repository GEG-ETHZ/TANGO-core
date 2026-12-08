# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A reference server around TANGO-core's stand-in loop, run inside the test process.

FastAPI's test client sends each request straight to the app, so the HTTP path is
exercised without a port or a network. Every session gets its own stand-in loop, and the
tests keep a handle on those loops to steer and observe them as TANGO's in-process tests do.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from external_model_examples import example_settings, initial_rock_temperature
from fastapi import FastAPI
from fastapi.testclient import TestClient
from stand_in_loop import StandInBackend

from tango_module_sdk.contract.subsurface_loop import SUBSURFACE_LOOP
from tango_module_sdk.server import create_app
from tango_universal_connector.client import HttpBackend
from tango_universal_connector.errors import tango_error_kind

STAND_IN_NAME = "stand-in loop"
"""The name the reference server reports for the stand-in loop."""


@dataclass(frozen=True)
class ServedStandIn:
    """A reference server and the stand-in loops it has created, one per session, in order."""

    app: FastAPI
    """The reference server."""
    models: list[StandInBackend] = field(default_factory=list)
    """The stand-in loop behind each session, in the order the sessions were created."""

    def client(self) -> TestClient:
        """Return a client that sends requests straight to the app; server errors come back as responses."""
        return TestClient(self.app, raise_server_exceptions=False)

    def backend(self) -> HttpBackend:
        """Return an HTTP backend that reaches this server."""
        return HttpBackend(self.client())


def serve_stand_in() -> ServedStandIn:
    """Return a reference server that gives every new session a fresh stand-in loop at the example site."""
    models: list[StandInBackend] = []

    def new_model() -> StandInBackend:
        model = StandInBackend(example_settings(), initial_rock_temperature())
        models.append(model)
        return model

    app = create_app(
        new_model,
        model_name=STAND_IN_NAME,
        contract=SUBSURFACE_LOOP,
        classify_error=tango_error_kind,
    )
    return ServedStandIn(app=app, models=models)
