# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Deprecated import path of ``tango_core.config.linked_quantities``.

Importing this module warns with a ``DeprecationWarning``. Import
``resolve_linked_quantities`` and ``expunge_linked_quantities`` from
``tango_core.config``, which also loads no solver.
"""

from __future__ import annotations

import warnings

from tango_core.config.linked_quantities import expunge_linked_quantities, resolve_linked_quantities

warnings.warn(
    "tango_core.workflows.linked_quantities is deprecated and will be removed in a future release; "
    "import resolve_linked_quantities and expunge_linked_quantities from tango_core.config instead.",
    DeprecationWarning,
    stacklevel=2,
)

__all__ = ["expunge_linked_quantities", "resolve_linked_quantities"]
