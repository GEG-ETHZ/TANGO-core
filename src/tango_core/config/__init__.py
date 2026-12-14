# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Logic that works on a config without building or running a workflow.

Import from here when a program needs to know what TANGO makes of a config
but does not simulate it: a web server that shows the values a config
leaves out, a sweep script that edits a config, a checker. It also holds
the spec classes (``specs.py``), the ``Circuit`` built from them
(``circuit.py``) and the ``catalog()`` of them (``catalog.py``).

Importing this package loads no solver. Nothing in it imports CoolProp,
TESPy, numpy, scipy or any of ``tango_core.components``,
``tango_core.orchestrators`` and ``tango_core.workflows``; the modules here
import only the standard library, pydantic, ``tango_core.core.constants``,
``tango_core.core.errors``, ``tango_core.core.physics_model_choices`` and
each other. ``Circuit.build()`` imports the solver when it is called. ``tests/unit/test_config_is_light.py``
fails when a module breaks this.

Example:
    >>> from tango_core.config import ConfigError, resolve_linked_quantities
    >>> config = {"components": {}}
    >>> resolve_linked_quantities(config)
    {'components': {}}
"""

from tango_core.config.catalog import catalog
from tango_core.config.circuit import Circuit, CircuitError, Connection, Issue, IssueLevel, spec_class
from tango_core.config.linked_quantities import expunge_linked_quantities, resolve_linked_quantities
from tango_core.config.specs import (
    ComponentSpec,
    GraphSurfaceSpec,
    LumpedReservoirSpec,
    NumericalInjectionWellSpec,
    NumericalProductionWellSpec,
    NumericalProductionWellWithPumpSpec,
    NumericalWellSpec,
    PortKind,
    ReservoirSpec,
    SurfaceSpec,
    WellSpec,
)
from tango_core.core.errors import ConfigError, TangoError

__all__ = [
    "Circuit",
    "CircuitError",
    "ComponentSpec",
    "ConfigError",
    "Connection",
    "GraphSurfaceSpec",
    "Issue",
    "IssueLevel",
    "LumpedReservoirSpec",
    "NumericalInjectionWellSpec",
    "NumericalProductionWellSpec",
    "NumericalProductionWellWithPumpSpec",
    "NumericalWellSpec",
    "PortKind",
    "ReservoirSpec",
    "SurfaceSpec",
    "TangoError",
    "WellSpec",
    "catalog",
    "expunge_linked_quantities",
    "resolve_linked_quantities",
    "spec_class",
]
