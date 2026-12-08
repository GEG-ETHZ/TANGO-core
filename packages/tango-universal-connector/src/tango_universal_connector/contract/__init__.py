# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""What crosses the process boundary, in pydantic only: the envelope, trial modes, error kinds, contracts.

Nothing in this package imports tango-core, and neither does the server kit (``sessions``,
``server``), so a model server can install them next to a model whose dependencies conflict
with TANGO's own. TANGO's side builds on them in ``wire``, ``errors`` and ``client``.
"""
