# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""What ``grouped_subsurface``'s external variant needs to reach its module, in process or over REST.

The module itself is not reached here; the RAFT module's runs are in ``test_raft_wrapper.py``, and
over REST in the connector's tests (``packages/tango-universal-connector/tests/test_http_raft.py``).
"""

from __future__ import annotations

import sys
from typing import Any

import pytest
from external_model_examples import example_config

from tango_core.core.errors import ConfigError
from tango_core.external.loop_connection import Connection, rest_loop_backend
from tango_core.workflows.workflow import Workflow

SERVER_URL = "http://127.0.0.1:8765"
"""Where a module's server would listen."""


def external_loop(**fields: Any) -> dict[str, Any]:
    """Return the RAFT example config with ``fields`` replacing its loop's connection fields."""
    config = example_config()
    loop = config["components"]["grouped_subsurface"]
    for name in ("module_config", "connection", "url"):
        loop.pop(name, None)
    loop.update(fields)
    return config


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"connection": Connection.IN_PROCESS.value}, "in_process needs module_config"),
        (
            {"connection": Connection.IN_PROCESS.value, "module_config": "raft.yaml", "url": SERVER_URL},
            "url is for connection rest",
        ),
        ({"connection": Connection.REST.value}, "rest needs url"),
        (
            {"connection": Connection.REST.value, "url": SERVER_URL, "module_config": "raft.yaml"},
            "leave module_config out",
        ),
    ],
)
def test_a_connection_without_what_it_needs_or_with_what_it_ignores_is_refused(
    fields: dict[str, str],
    message: str,
) -> None:
    """Each connection takes what it uses, and nothing it would silently ignore."""
    with pytest.raises(ConfigError, match=message):
        Workflow(external_loop(**fields))


def test_an_unknown_connection_is_refused() -> None:
    """A connection other than in_process or rest is refused when the config is read."""
    with pytest.raises(ConfigError, match="connection"):
        Workflow(external_loop(connection="carrier_pigeon", module_config="raft.yaml"))


def test_rest_without_the_connector_package_is_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Over REST, TANGO needs the connector package; without it the module cannot be reached."""
    for package in ("tango_universal_connector", "tango_universal_connector.client"):
        monkeypatch.setitem(sys.modules, package, None)

    with pytest.raises(ConfigError, match="'raft' over REST needs the tango-universal-connector package"):
        rest_loop_backend("raft", SERVER_URL)


def test_a_module_no_package_registers_is_refused_when_the_workflow_is_built() -> None:
    """A misspelt module name is a ConfigError listing the installed modules."""
    with pytest.raises(ConfigError, match="'rafts'"):
        Workflow(
            external_loop(module="rafts", connection=Connection.IN_PROCESS.value, module_config="raft.yaml"),
        )
