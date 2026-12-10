# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RAFT, a wellbore and rock simulator, as a subsurface-loop module of TANGO.

``backend`` drives RAFT under the subsurface-loop contract, ``module`` is the entry TANGO finds
under the ``tango.modules`` entry-point group, and ``serve`` is the command that serves RAFT over
the contract's REST API. The package needs TANGO's module SDK, never tango-core.
"""
