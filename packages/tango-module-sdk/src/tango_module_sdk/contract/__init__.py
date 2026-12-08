# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""What crosses the process boundary: the routes, the envelope, trial modes, error kinds and contracts.

The messages are pydantic models. TANGO's side of the connector (``tango_universal_connector``)
builds on the same routes and messages, so both sides validate every request and answer
against one definition.
"""
