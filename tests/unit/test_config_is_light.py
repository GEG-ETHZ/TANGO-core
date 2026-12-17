# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""``tango_core.config`` imports without a solver, and its former import path warns.

Each check runs in a fresh interpreter, because the test process itself has
long since loaded the solver libraries.
"""

from __future__ import annotations

import subprocess
import sys

HEAVY = (
    "CoolProp",
    "tespy",
    "numpy",
    "scipy",
    "pandas",
    "matplotlib",
    "sklearn",
    "pymoo",
    "plotly",
    "tango_core.components",
    "tango_core.orchestrators",
    "tango_core.workflows",
)
"""Libraries and TANGO packages that importing ``tango_core.config`` must not load."""

IMPORT_EVERY_MODULE = f"""
import importlib, pkgutil, sys
import tango_core.config
for module in pkgutil.walk_packages(tango_core.config.__path__, "tango_core.config."):
    importlib.import_module(module.name)
loaded = sorted(
    name for name in {HEAVY!r} if any(m == name or m.startswith(name + ".") for m in sys.modules)
)
sys.exit(f"tango_core.config loaded: {{loaded}}" if loaded else 0)
"""

IMPORT_FORMER_PATH = """
import warnings
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    from tango_core.workflows.linked_quantities import resolve_linked_quantities
import tango_core.config
assert resolve_linked_quantities is tango_core.config.resolve_linked_quantities
deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
assert any("tango_core.config" in str(w.message) and w.filename == "<string>" for w in deprecations), caught
"""


def run_python(script: str) -> subprocess.CompletedProcess[str]:
    """Run ``script`` in a fresh interpreter and return what it did."""
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_no_module_of_the_config_package_loads_a_solver() -> None:
    """Importing every module of ``tango_core.config`` loads none of ``HEAVY``."""
    done = run_python(IMPORT_EVERY_MODULE)

    assert done.returncode == 0, done.stderr


def test_the_former_import_path_still_works_and_warns_the_caller() -> None:
    """``tango_core.workflows.linked_quantities`` gives the same function and a ``DeprecationWarning``."""
    done = run_python(IMPORT_FORMER_PATH)

    assert done.returncode == 0, done.stderr
