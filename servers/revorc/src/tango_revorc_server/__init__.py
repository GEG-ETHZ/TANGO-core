# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RevORC (RevORCHP-SM) served as a surface-plant module of TANGO's universal connector.

The package runs in RevORC's own environment and needs only the connector's model side:
``config`` reads the module config TANGO names, ``mapping`` converts between the contract's SI
operating points and RevORC's native rows, ``plant`` is the stateless model the server kit
serves, and ``serve`` is the command that starts the server.
"""
