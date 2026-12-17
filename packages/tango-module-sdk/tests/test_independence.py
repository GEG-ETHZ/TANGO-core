# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The SDK needs neither tango-core nor TANGO's side of the connector, so a module's server runs without them.

Only the SDK's server needs a web framework, so tango-core can depend on the contracts and
sessions without one. The checks read the SDK's source files and its declared dependencies;
they run none of their code.
"""

from __future__ import annotations

import ast
from importlib.metadata import requires
from pathlib import Path

from packaging.requirements import Requirement

import tango_module_sdk

SDK_DISTRIBUTION = "tango-module-sdk"
"""The SDK's distribution name, as its ``pyproject.toml`` declares it."""
SDK_SOURCES = Path(tango_module_sdk.__file__).parent
"""The SDK's package folder."""
TANGO_PACKAGES = frozenset({"tango_core", "tango_universal_connector"})
"""The packages a module's server must not need: TANGO itself and TANGO's side of the connector."""
TANGO_DISTRIBUTIONS = ("tango-core", "tango-universal-connector")
"""The same, as distribution names in a dependency list."""
SERVER_SOURCE = SDK_SOURCES / "server.py"
"""The SDK's server, which imports a web framework."""
CONFORMANCE_SOURCES = SDK_SOURCES / "conformance"
"""The conformance checks, which serve a module with the SDK's server in memory."""
WEB_FRAMEWORKS = frozenset({"fastapi", "starlette", "uvicorn"})
"""The packages that serve HTTP."""
SERVER_EXTRA = "server"
"""The extra that adds what the SDK's server needs."""


def imported_packages(source: Path) -> set[str]:
    """Return the top-level package of every absolute import in ``source``, inside functions too."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    packages: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            packages.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
            packages.add(node.module.partition(".")[0])
    return packages


def only_with_extra(requirement: Requirement, extra: str) -> bool:
    """Return whether ``requirement`` is installed with ``extra`` and not without it."""
    marker = requirement.marker
    return marker is not None and marker.evaluate({"extra": extra}) and not marker.evaluate({"extra": ""})


def test_no_sdk_module_imports_tango() -> None:
    """No file of the SDK imports tango-core or TANGO's side of the connector."""
    sources = sorted(SDK_SOURCES.rglob("*.py"))
    found = {
        str(source.relative_to(SDK_SOURCES)): sorted(imported_packages(source) & TANGO_PACKAGES)
        for source in sources
    }

    assert sources
    assert {name: packages for name, packages in found.items() if packages} == {}


def test_the_sdk_declares_no_tango_dependency() -> None:
    """The SDK's installed metadata lists neither tango-core nor TANGO's side of the connector."""
    dependencies = requires(SDK_DISTRIBUTION) or []

    assert dependencies
    assert [d for d in dependencies if d.startswith(TANGO_DISTRIBUTIONS)] == []


def test_the_check_finds_an_import_inside_a_function(tmp_path: Path) -> None:
    """An import inside a function counts too, which shows the check reads the whole file."""
    source = tmp_path / "lazy.py"
    source.write_text("def load():\n    from tango_core.core import errors\n", encoding="utf-8")

    assert imported_packages(source) == {"tango_core"}


def needs_the_server(source: Path) -> bool:
    """Return whether ``source`` is the SDK's server or one of the checks that run it."""
    return source == SERVER_SOURCE or CONFORMANCE_SOURCES in source.parents


def test_only_the_server_and_its_checks_import_a_web_framework() -> None:
    """The contracts, sessions and timing import no web framework; tango-core depends on them."""
    found = {
        str(source.relative_to(SDK_SOURCES)): sorted(imported_packages(source) & WEB_FRAMEWORKS)
        for source in sorted(SDK_SOURCES.rglob("*.py"))
        if not needs_the_server(source)
    }

    assert {name: packages for name, packages in found.items() if packages} == {}


def test_fastapi_is_a_dependency_of_the_server_extra_only() -> None:
    """Installing the SDK brings no FastAPI; ``tango-module-sdk[server]`` does."""
    requirements = [Requirement(d) for d in requires(SDK_DISTRIBUTION) or []]
    fastapi = [r for r in requirements if r.name == "fastapi"]

    assert fastapi
    assert [str(r) for r in fastapi if not only_with_extra(r, SERVER_EXTRA)] == []
