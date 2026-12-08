# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's side of the universal connector: a module reached over its contract's REST API.

The contracts and the server a module runs are in ``tango_module_sdk``, which needs no
tango-core. This package is TANGO's side and uses tango-core:

- ``client.HttpBackend`` implements TANGO's ``ModelBackend`` over HTTP, so a wrapper reaches a
  module in another process exactly as it reaches one in TANGO's own process;
- ``plant_client.HttpSurfacePlantBackend`` reaches a surface-plant module;
- ``wire`` is the subsurface-loop contract built on TANGO's loop messages;
- ``errors`` maps the errors a server reports to TANGO's;
- ``timing`` keeps each backend's call timings;
- ``serve_raft`` serves RAFT.
"""
