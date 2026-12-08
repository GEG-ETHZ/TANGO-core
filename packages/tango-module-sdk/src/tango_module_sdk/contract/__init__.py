# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""What crosses the process boundary, in pydantic only: the envelope, trial modes, error kinds, contracts.

TANGO's side of the connector (``tango_universal_connector``) builds on the same messages, so
both sides validate every request and answer against one definition.
"""
