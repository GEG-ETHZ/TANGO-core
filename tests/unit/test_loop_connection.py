# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""What ``grouped_subsurface``'s external variant names in the scenario, and how its module is reached.

The module itself is not reached here; a loop module's runs are in ``test_external_loop.py``,
servers TANGO starts or uses in ``test_module_servers.py``, and over REST in the connector's tests
(``packages/tango-universal-connector/tests/test_http_loop_module.py``).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from external_model_examples import example_config, in_process_modules

from tango_core.core.errors import ConfigError
from tango_core.external.loop_connection import rest_loop_backend
from tango_core.external.module_servers import using_modules
from tango_core.workflows.workflow import Workflow

SERVER_URL = "http://127.0.0.1:8765"
"""Where a module's server would listen."""


def external_loop(**fields: Any) -> dict[str, Any]:
    """Return the external-loop example config with ``fields`` added to its loop, or replacing its own."""
    config = example_config()
    config["components"]["grouped_subsurface"].update(fields)
    return config


def without_template() -> dict[str, Any]:
    """Return the external-loop example config whose loop names no template."""
    config = example_config()
    del config["components"]["grouped_subsurface"]["template"]
    return config


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (without_template(), "template"),
        (external_loop(template="../loop.yaml"), "template"),
        (external_loop(template="/etc/loop.yaml"), "template"),
        (external_loop(connection="in_process"), "connection"),
        (external_loop(url=SERVER_URL), "url"),
        (external_loop(module_config="loop.yaml"), "module_config"),
    ],
    ids=["no-template", "climbing-template", "absolute-template", "connection", "url", "module-config"],
)
def test_the_scenario_names_the_module_and_its_template_only(config: dict[str, Any], message: str) -> None:
    """A loop needs a template named inside the module's folder; how the module runs is the modules file's."""
    with pytest.raises(ConfigError, match=message):
        Workflow(config)


def test_rest_without_the_connector_package_is_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Over REST, TANGO needs the connector package; without it the module cannot be reached."""
    for package in ("tango_universal_connector", "tango_universal_connector.client"):
        monkeypatch.setitem(sys.modules, package, None)

    with pytest.raises(ConfigError, match="'my_loop' over REST needs the tango-universal-connector package"):
        rest_loop_backend("my_loop", SERVER_URL)


def test_a_module_no_package_registers_is_refused_when_the_workflow_is_built(tmp_path: Path) -> None:
    """A misspelt module name is a ConfigError listing the installed modules."""
    with (
        using_modules(in_process_modules("my_loops", tmp_path)),
        pytest.raises(ConfigError, match="'my_loops'"),
    ):
        Workflow(external_loop(module="my_loops"))
